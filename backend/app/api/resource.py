"""Generic resource controller - list/detail/create/update/delete.

One blueprint serves every registered resource. Every request is:
  1. authenticated (login_required),
  2. row-scoped via apply_scope (tenant + role isolation),
  3. write-gated by the resource's write_roles,
  4. audited on every write.

Query params (list):  ?page=&page_size=&search=&sort=&order=&<filter_col>=value
"""
import uuid
from datetime import datetime, date, time

from flask import Blueprint, request, jsonify, abort, current_app
from sqlalchemy import and_, or_, asc, desc

from app.extensions import db
from app.models.base import GUID
from app.api.registry import DELETE_BLOCKERS, LOCKED_MESSAGE, REGISTRY
from app.rbac import login_required, current_user, apply_scope, can_access_row
from app.rbac.roles import Role
from app.services import audit
from app.services.cache import cached_json
from app.services.academic_year import guard_closed_year, is_past_year

bp = Blueprint("resources", __name__, url_prefix="/api")


def _cfg(name):
    cfg = REGISTRY.get(name)
    if cfg is None:
        abort(404, description=f"Unknown resource '{name}'")
    return cfg


def _require_view(cfg, user):
    """Block roles that may not view this resource at all (defence in depth)."""
    if cfg.view_roles and user.role not in cfg.view_roles:
        abort(403, description="This section is not available for your role")


def _serialise(cfg, obj, download=False):
    """`download`: for a list's Download - without what only the screens use
    (closed year, locked fields), which costs a lookup per record."""
    data = obj.to_dict()
    if not download:
        # from an academic year that has ended: closed, the screens offer no changes
        data["past_year"] = is_past_year(obj)
    if cfg.locked_once_used and not download:
        # the fields an edit form shows read-only, and why (each check asked once)
        used = {}
        data["locked_fields"] = {k: msg for k, (in_use, msg) in cfg.locked_once_used.items()
                                 if used.setdefault(in_use, in_use(obj))}
    if cfg.computed:
        try:
            data.update(cfg.computed(obj) or {})
        except Exception:  # computed display fields must never break a read
            pass
    for child in cfg.children:
        rows = (
            db.session.query(child.model)
            .filter(
                getattr(child.model, child.parent_fk) == obj.id,
                child.model.is_deleted.is_(False),
            )
            .all()
        )
        data[child.payload_key] = [
            {f: (str(getattr(r, f)) if isinstance(getattr(r, f), uuid.UUID) else getattr(r, f))
             for f in child.fields}
            for r in rows
        ]
    return data


def _write_children(cfg, obj, payload, user):
    """Replace a parent's child collections from the request body.

    Sent as a whole list (`student_marks: [{student_id, present}, ...]`), so a
    re-save of the entry is the full truth for that day - rows that disappear
    from the list are removed rather than left behind as ghosts. A key that is
    absent from the body leaves the existing collection untouched.
    """
    for child in cfg.children:
        if child.payload_key not in payload:
            continue
        incoming = payload.get(child.payload_key) or []
        if not isinstance(incoming, list):
            abort(400, description=f"'{child.payload_key}' must be a list")
        if "student_id" in child.fields:
            _check_students_in_scope(incoming, user)
        existing = (
            db.session.query(child.model)
            .filter(getattr(child.model, child.parent_fk) == obj.id)
            .all()
        )
        for row in existing:
            db.session.delete(row)
        db.session.flush()
        for item in incoming:
            if not isinstance(item, dict):
                continue
            data = {f: _coerce(child.model, f, item.get(f)) for f in child.fields}
            if not data.get(child.fields[0]):
                continue  # no subject (e.g. no student_id) - skip the row
            data[child.parent_fk] = obj.id
            if hasattr(child.model, "organisation_id"):
                data["organisation_id"] = obj.organisation_id
            row = child.model(**data)
            if hasattr(row, "created_by"):
                row.created_by = user.id
            db.session.add(row)
        db.session.flush()


def _check_students_in_scope(items, user):
    """Every student a list of marks names must be one this user can see."""
    from app.models.student import Student
    wanted = set()
    for item in items:
        sid = _coerce(Student, "id", (item or {}).get("student_id")) if isinstance(item, dict) else None
        if sid is not None:
            wanted.add(sid)
    if not wanted:
        return
    if not all(isinstance(s, uuid.UUID) for s in wanted):
        abort(400, description="Unknown student in the list.")
    q = db.session.query(Student.id).filter(Student.id.in_(wanted), Student.is_deleted.is_(False))
    seen = {r[0] for r in apply_scope(q, Student, user).all()}
    if wanted - seen:
        abort(400, description="The list names a student outside your classes.")


def _coerce(model, fieldname, value):
    """Best-effort coercion of query/body strings to column python types."""
    col = model.__table__.columns.get(fieldname)
    if col is None or value is None:
        return value
    # UUID/GUID columns: coerce strings to UUID regardless of python_type support
    if isinstance(col.type, GUID) or fieldname == "id" or fieldname.endswith("_id"):
        if isinstance(value, str):
            try:
                return uuid.UUID(value)
            except (ValueError, TypeError):
                return value
        return value
    try:
        pytype = col.type.python_type
    except NotImplementedError:
        return value
    try:
        if pytype is bool:
            if isinstance(value, bool):
                return value
            return str(value).lower() in ("1", "true", "yes", "on")
        if pytype in (int,):
            return int(value)
        if pytype is float:
            return float(value)
        if pytype is uuid.UUID:
            return uuid.UUID(str(value))
        if pytype is datetime and isinstance(value, str):
            return datetime.fromisoformat(value)
        if pytype is date and isinstance(value, str):
            return date.fromisoformat(value[:10])
        if pytype is time and isinstance(value, str):
            return time.fromisoformat(value)
    except (ValueError, TypeError):
        return value
    return value


LOCATION_NEEDED = ("We need your location to save this. Click \u201cDetect My Location\u201d "
                   "at the top of the page and allow location access.")


def _missing_required(cfg, obj, payload=None):
    """The required fields left empty: all of them for a new record; for an
    edit (payload given) only the ones it tries to blank."""
    missing = []
    for name, label in cfg.required.items():
        if payload is not None:
            sent = name in payload or (name == "location" and ("location_lat" in payload or "location_lng" in payload))
            if not sent:
                continue
        if getattr(obj, name, None) in (None, ""):
            missing.append(label)
    if missing:
        abort(400, description="Please fill in: " + ", ".join(missing) + ".")


def _set_manual_location(obj, payload):
    """A point typed in (or picked) by an admin, sent as location_lat /
    location_lng. Both blank clears it; absent leaves it as it is."""
    from app.models.geo import point_wkt
    if "location_lat" not in payload and "location_lng" not in payload:
        return
    lat, lng = payload.get("location_lat"), payload.get("location_lng")
    if lat in (None, "") and lng in (None, ""):
        obj.location = None
        return
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        abort(400, description="Enter both latitude and longitude as numbers.")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        abort(400, description="Latitude must be -90 to 90 and longitude -180 to 180.")
    obj.location = point_wkt(lat, lng)


def _capture_location(obj, payload, user):
    """Where the record was made. The browser sends the fix the server sealed
    when it was detected (`location_fix`, see services/location_seal.py) -
    never typed by anyone, and refused if it was altered. Trainers must send
    one."""
    from app.rbac.roles import Role
    from app.services.location_seal import LocationError, verify

    fix = payload.get("location_fix")
    if not fix:
        if user.role == Role.TRAINER.value:
            abort(400, description=LOCATION_NEEDED)
        return
    try:
        lat, lng, accuracy, captured_at = verify(user.id, fix)
    except LocationError as exc:
        abort(400, description=str(exc))
    obj.set_location(lat, lng, accuracy, captured_at)


def _iso_date(value):
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _in_district(q, model, district_id):
    """Only the records of schools in one district. A record carries its
    school directly, or through its lab, student or equipment; anything else
    can't be placed in a district, so nothing of it is shown."""
    from sqlalchemy import false
    from app.models.geography import School
    from app.models.lab import Lab
    from app.models.operations import LabEquipment
    from app.models.student import Student
    try:
        did = uuid.UUID(str(district_id))
    except ValueError:
        return q.filter(false())
    schools = db.session.query(School.id).filter(School.district_id == did)
    if hasattr(model, "district_id"):
        return q.filter(model.district_id == did)
    for col in ("school_id", "linked_school_id"):
        if hasattr(model, col):
            return q.filter(getattr(model, col).in_(schools))
    for col, anchor in (("lab_id", Lab), ("student_id", Student), ("equipment_id", LabEquipment)):
        if hasattr(model, col):
            return q.filter(getattr(model, col).in_(
                db.session.query(anchor.id).filter(anchor.school_id.in_(schools))))
    return q.filter(false())


@bp.get("/<resource>")
@login_required
@cached_json("list_resource", ttl=60)
def list_resource(resource):
    cfg = _cfg(resource)
    user = current_user()
    _require_view(cfg, user)
    model = cfg.model
    q = _list_query(cfg, user)

    if cfg.page_by:
        return jsonify(_grouped_page(cfg, q))

    q = _sorted(cfg, q)
    page, page_size = _page_args()

    # ?focus=<id> (a notification's record): open on the page that holds it,
    # under these same filters and this order - and say whether it's there
    focus = None
    if request.args.get("focus"):
        wanted = str(request.args["focus"])
        ids = [str(i) for (i,) in q.with_entities(model.id).all()]
        found = wanted in ids
        if found:
            page = ids.index(wanted) // page_size + 1
        focus = {"id": wanted, "found": found, "page": page}

    total = q.count()
    rows = q.limit(page_size).offset((page - 1) * page_size).all()

    return jsonify({
        "data": [_serialise(cfg, r) for r in rows],
        "pagination": {
            "page": page, "page_size": page_size, "total": total,
            "pages": (total + page_size - 1) // page_size,
        },
        **({"focus": focus} if focus else {}),
    })


# a list's Download (an Excel file the browser makes): the coordinator
# (district manager), the org admin and the super admin
EXPORT_ROLES = {Role.SUPER_ADMIN.value, Role.ORG_ADMIN.value, Role.DISTRICT_MANAGER.value}
EXPORT_MAX = 20000


@bp.get("/<resource>/export")
@login_required
def export_resource(resource):
    """Every record the list shows under its filters, search and scope - not
    just one page - for its Download button. A trainer's or principal's
    profile comes too, sensitive numbers masked as on screen. Each download
    is in the audit log."""
    cfg = _cfg(resource)
    user = current_user()
    _require_view(cfg, user)
    if user.role not in EXPORT_ROLES:
        abort(403, description="Downloads are for the coordinator and the admins.")
    q = _sorted(cfg, _list_query(cfg, user))
    total = q.count()
    if total > EXPORT_MAX:
        abort(400, description=f"That's {total:,} records - narrow the filters to {EXPORT_MAX:,} or fewer to download them.")
    # Each record names its trainer, school, verifier ... The session holds
    # what it loads only weakly, so without this every record would fetch
    # them again; kept here, each is fetched once for the whole download.
    from sqlalchemy import event
    session, kept = db.session(), []
    keep = lambda _session, instance: kept.append(instance)  # noqa: E731
    event.listen(session, "loaded_as_persistent", keep)
    try:
        rows = []
        for obj in q.all():
            data = _serialise(cfg, obj, download=True)
            if cfg.profile_role:
                from app.api.profile import admin_profile_view
                data.update(admin_profile_view(cfg.profile_role, obj, pictures=False))
            rows.append(data)
    finally:
        event.remove(session, "loaded_as_persistent", keep)
    audit.record(user, "download", cfg.model.__tablename__, None,
                 after={"label": f"{total} record{'s' if total != 1 else ''}",
                        "filters": {k: v for k, v in request.args.items() if k not in ("page", "page_size")}},
                 tell_super_admin=False)
    db.session.commit()
    return jsonify({"data": rows, "total": total})


def _list_query(cfg, user):
    """The records a list shows - scope, search, filters, period - before
    sorting and paging (the list, and its Download)."""
    model = cfg.model
    q = db.session.query(model)
    if hasattr(model, "is_deleted"):
        # ?deleted=all / only: an org admin's list shows what they deleted
        # too (to restore it); everyone else - and every dropdown - never does
        shown = request.args.get("deleted") if cfg.can_delete(user.role) else None
        if shown == "only":
            q = q.filter(model.is_deleted.is_(True))
        elif shown != "all":
            q = q.filter(model.is_deleted.is_(False))
    q = apply_scope(q, model, user)

    # Super Admin is cross-org: let them slice any tenant list by organisation.
    oid = request.args.get("organisation_id")
    if oid and user.role == Role.SUPER_ADMIN.value and hasattr(model, "organisation_id"):
        q = q.filter(model.organisation_id == _coerce(model, "organisation_id", oid))

    # --- search ---
    # any words, in the record or in its school / district / VT / student's
    # names (services/list_search.py)
    from app.services.list_search import search_clause
    found = search_clause(model, cfg.search, request.args.get("search", ""))
    if found is not None:
        q = q.filter(found)

    # --- filters ---
    # A comma-separated value means "any of these" - needed because sections
    # are picked as a set ("9A and 9B"), and handy for every other filter too.
    for col in cfg.filters:
        if col in (cfg.extra_filters or {}):
            continue  # applied below, by its own function
        if col in request.args and request.args.get(col) != "":
            raw = request.args.get(col)
            column = getattr(model, col)
            if "," in raw:
                vals = [_coerce(model, col, v.strip()) for v in raw.split(",") if v.strip()]
                q = q.filter(column.in_(vals or [None]))
            else:
                q = q.filter(column == _coerce(model, col, raw))

    # filters that need a join or subquery rather than a column comparison
    for param, fn in (cfg.extra_filters or {}).items():
        val = request.args.get(param)
        if val:
            q = fn(q, model, _coerce(model, param, val))

    # ?in_district= : a district picked over a school-level list - every school in it
    if request.args.get("in_district"):
        q = _in_district(q, model, request.args["in_district"])

    # ?date_from= / ?date_to= : the period a dashboard number counted, so the
    # list it opens shows the same records
    if cfg.date_field and hasattr(model, cfg.date_field):
        col = getattr(model, cfg.date_field)
        day_from, day_to = _iso_date(request.args.get("date_from")), _iso_date(request.args.get("date_to"))
        if day_from:
            q = q.filter(col >= day_from)
        if day_to:
            q = q.filter(col <= day_to)
    return q


def _sorted(cfg, q):
    model = cfg.model
    sort_col, sort_dir = cfg.default_sort
    req_sort = request.args.get("sort")
    if req_sort in cfg.sortable:
        sort_col = req_sort
    if request.args.get("order") in ("asc", "desc"):
        sort_dir = request.args.get("order")
    if hasattr(model, sort_col):
        col = getattr(model, sort_col)
        q = q.order_by(asc(col) if sort_dir == "asc" else desc(col))
    return q.order_by(model.id)   # a fixed order for ties, so a row stays on the same page


def _page_args():
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    max_size = current_app.config["MAX_PAGE_SIZE"]
    try:
        page_size = int(request.args.get("page_size", current_app.config["DEFAULT_PAGE_SIZE"]))
    except ValueError:
        page_size = current_app.config["DEFAULT_PAGE_SIZE"]
    return page, max(1, min(page_size, max_size))


def _grouped_page(cfg, q):
    """A page of whole groups (cfg.page_by - a trainer's day), so a Punch In
    and its Punch Out never land on different pages. Paging counts groups;
    the first group column (the date) is newest first unless ?order=asc."""
    model = cfg.model
    group_cols, inner = cfg.page_by
    keys = [getattr(model, c) for c in group_cols]
    newest = request.args.get("order") != "asc"
    head = desc(keys[0]) if newest else asc(keys[0])
    groups = q.with_entities(*keys).distinct().order_by(head, *keys[1:])
    page, page_size = _page_args()

    # ?focus=<id>: the page that holds the group the record is in
    focus = None
    if request.args.get("focus"):
        wanted = str(request.args["focus"])
        rid = _coerce(model, "id", wanted)
        hit = (q.filter(model.id == rid).with_entities(*keys).first()
               if isinstance(rid, uuid.UUID) else None)
        order = [tuple(g) for g in groups.all()]
        found = hit is not None and tuple(hit) in order
        if found:
            page = order.index(tuple(hit)) // page_size + 1
        focus = {"id": wanted, "found": found, "page": page}

    total = groups.count()
    chosen = groups.limit(page_size).offset((page - 1) * page_size).all()
    rows = []
    if chosen:
        # (== None is IS NULL - a record with no trainer still finds its group)
        in_page = or_(*[and_(*[k == v for k, v in zip(keys, g)]) for g in chosen])
        rows = q.filter(in_page).order_by(
            head, *keys[1:], *[asc(getattr(model, c)) for c in inner], model.id).all()
    return {
        "data": [_serialise(cfg, r) for r in rows],
        "pagination": {
            "page": page, "page_size": page_size, "total": total,
            "pages": (total + page_size - 1) // page_size,
        },
        **({"focus": focus} if focus else {}),
    }


@bp.get("/<resource>/trash")
@login_required
@cached_json("list_trash", ttl=60)
def list_trash(resource):
    """Soft-deleted rows (Recycle Bin) - visible to writers, for restore."""
    cfg = _cfg(resource)
    user = current_user()
    if not cfg.can_delete(user.role):
        abort(403, description="Only editors can view the recycle bin")
    model = cfg.model
    if not hasattr(model, "is_deleted"):
        return jsonify({"data": [], "pagination": {"page": 1, "pages": 1, "total": 0, "page_size": 25}})
    q = db.session.query(model).filter(model.is_deleted.is_(True))
    q = apply_scope(q, model, user).order_by(model.updated_at.desc())
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    page_size = current_app.config["DEFAULT_PAGE_SIZE"]
    total = q.count()
    rows = q.limit(page_size).offset((page - 1) * page_size).all()
    return jsonify({
        "data": [_serialise(cfg, r) for r in rows],
        "pagination": {"page": page, "page_size": page_size, "total": total,
                       "pages": (total + page_size - 1) // page_size},
    })


# the set-up records others hang off: one of these deleted means what's
# under it can't come back until it does
PARENT_TABLES = {"state": "state", "district": "district", "school": "school", "lab": "lab",
                 "sector": "sector", "job_role": "job role"}


def _deleted_parent(obj):
    """The deleted record this one sits under (a lab's school ...), if any."""
    for col in obj.__table__.columns:
        for fk in col.foreign_keys:
            table = fk.column.table
            if table.name not in PARENT_TABLES or getattr(obj, col.name, None) is None:
                continue
            parent = db.session.execute(
                db.select(table.c.is_deleted, *[c for c in (table.c.get("name"),) if c is not None])
                .where(table.c.id == getattr(obj, col.name))).first()
            if parent and parent[0]:
                name = f" '{parent[1]}'" if len(parent) > 1 else ""
                return f"Restore its {PARENT_TABLES[table.name]}{name} first."
    return None


def sync_login(obj):
    """A trainer's / principal's login follows them: off once they've left -
    deleted, or a trainer marked exited - and on again when they're restored
    or back at work (switched off, never removed; rbac/decorators.py ends a
    session already open)."""
    from sqlalchemy import or_
    from app.models.user import User
    if getattr(obj, "user_id", None):
        login = db.session.get(User, obj.user_id)
        if login and not login.is_deleted:
            left = getattr(obj, "is_deleted", False) or getattr(obj, "trainer_status", None) == "exited"
            if left and hasattr(obj, "trainer_status"):
                # the same login still at work on another trainer record (moved
                # to a new lab as a new record): it stays on
                model = type(obj)
                left = not db.session.query(model.id).filter(
                    model.user_id == obj.user_id, model.id != obj.id, model.is_deleted.is_(False),
                    or_(model.trainer_status.is_(None), model.trainer_status != "exited")).first()
            login.status = "disabled" if left else "active"


@bp.post("/<resource>/<uid>/restore")
@login_required
def restore_resource(resource, uid):
    cfg = _cfg(resource)
    user = current_user()
    if not cfg.can_delete(user.role):
        abort(403, description="You cannot restore this record")
    obj = db.session.get(cfg.model, uid)
    if obj is None or not getattr(obj, "is_deleted", False):
        abort(404)
    if not can_access_row(obj, user):
        abort(403, description="Outside your scope")
    blocked = _deleted_parent(obj)
    if blocked:
        abort(400, description=blocked)
    obj.is_deleted = False
    obj.status = "active"
    if hasattr(obj, "updated_by"):
        obj.updated_by = user.id
    db.session.flush()
    # back in the list, it must still fit (e.g. a trainer's job role taken meanwhile)
    if cfg.validate:
        err = cfg.validate(obj, user, False)
        if err:
            db.session.rollback()
            abort(400, description=err)
    if cfg.profile_role:
        sync_login(obj)          # an exited trainer stays switched off
    audit.record(user, "restore", cfg.model.__tablename__, obj.id, after={"restored": True})
    db.session.commit()
    return jsonify({"restored": True, "id": str(obj.id)})


@bp.get("/<resource>/<uid>")
@login_required
@cached_json("get_resource", ttl=60)
def get_resource(resource, uid):
    cfg = _cfg(resource)
    user = current_user()
    _require_view(cfg, user)
    obj = db.session.get(cfg.model, uid)
    if obj is None or getattr(obj, "is_deleted", False):
        abort(404)
    if not can_access_row(obj, user):
        abort(403, description="Outside your scope")
    data = _for_viewing(cfg, _serialise(cfg, obj))
    if cfg.profile_role and cfg.can_edit(user.role):
        from app.api.profile import admin_profile_view
        data.update(admin_profile_view(cfg.profile_role, obj))
    return jsonify(data)


def _apply_profile(cfg, obj, payload, user):
    """The profile part of an admin's trainer / principal form."""
    from app.api.profile import Invalid, apply_admin_profile
    try:
        apply_admin_profile(cfg.profile_role, obj, payload, user, base_fields=cfg.writable)
    except Invalid as exc:
        db.session.rollback()
        abort(400, description=str(exc))
    db.session.flush()


def _check_choices(cfg, data, obj=None):
    """An answer from a fixed list (cfg.choice_fields) is one of today's
    choices - unless it is the one the record (`obj`, when editing) already
    holds: a choice since retired stays on the records that had it."""
    from app.api import enums
    for k, (key, message) in cfg.choice_fields.items():
        v = data.get(k)
        if v in (None, "") or (obj is not None and str(v) == str(getattr(obj, k, None))):
            continue
        if v not in enums.values(key):
            abort(400, description=message)


def _create_login(cfg, obj, user, payload=None):
    from app.api.users import LoginError, create_login_for
    try:
        if cfg.creates_login:
            return cfg.creates_login(obj, payload or {}, user)
        return create_login_for(cfg.profile_role, obj, user)
    except LoginError as exc:
        db.session.rollback()
        abort(400, description=str(exc))


def _for_viewing(cfg, data):
    """One record opened on its own (the View window): a link for each stored
    file (photos, a report) and the name of each student in its lists, not just their ids."""
    from app.models.student import Student
    from app.services import storage

    for key in [k for k in data if k.endswith("_url")]:    # photos, the report, the TC ...
        path = data.get(key)
        if path and isinstance(path, str):
            try:
                data[key.replace("_url", "_src")] = path if str(path).startswith("http") else storage.presign_download(path)
            except Exception:  # storage not set up locally: just no picture
                data[key.replace("_url", "_src")] = None
    for child in cfg.children:
        rows = data.get(child.payload_key) or []
        ids = [r["student_id"] for r in rows if r.get("student_id")]
        if not ids:
            continue
        found = {str(s.id): s for s in db.session.query(Student).filter(Student.id.in_(ids))}
        for r in rows:
            s = found.get(str(r.get("student_id")))
            r["student_name"] = s.full_name if s else None
            r["roll_number"] = s.roll_number if s else None
            r["section"] = s.section if s else None
    return data


@bp.post("/<resource>")
@login_required
def create_resource(resource):
    cfg = _cfg(resource)
    user = current_user()
    if not cfg.can_create(user.role):
        abort(403, description="You cannot create this record")

    payload = request.get_json(silent=True) or {}
    data = {k: payload.get(k) for k in cfg.writable if k in payload}
    for k, v in list(data.items()):
        data[k] = _coerce(cfg.model, k, v)
    _check_choices(cfg, data)

    # tenant stamp - never trust a client-supplied org id (spec 7.8)
    if hasattr(cfg.model, "organisation_id"):
        from app.rbac.roles import Role
        if user.role == Role.SUPER_ADMIN.value and payload.get("organisation_id"):
            data["organisation_id"] = _coerce(cfg.model, "organisation_id", payload["organisation_id"])
        elif user.role != Role.SUPER_ADMIN.value:
            data["organisation_id"] = user.organisation_id

    obj = cfg.model(**data)
    if cfg.prepare:
        err = cfg.prepare(obj, user)
        if err:
            abort(400, description=err)
    if cfg.captures_location:
        _capture_location(obj, payload, user)
    if cfg.manual_location:
        _set_manual_location(obj, payload)
    _missing_required(cfg, obj)
    guard_closed_year(obj, user, creating=True)     # nothing new in a closed year
    if hasattr(obj, "created_by"):
        obj.created_by = user.id
    db.session.add(obj)
    db.session.flush()

    # Business-rule check (e.g. a trainer logging outside their own subject).
    if cfg.validate:
        err = cfg.validate(obj, user, True)
        if err:
            db.session.rollback()
            abort(400, description=err)

    if cfg.children:
        _write_children(cfg, obj, payload, user)
    if cfg.profile_role:
        _apply_profile(cfg, obj, payload, user)
    if cfg.on_saved:
        cfg.on_saved(obj, user, True, None)
    # a new trainer / principal gets their login now; its password goes back
    # in this one response and is never shown again
    login = (_create_login(cfg, obj, user, payload) if cfg.creates_login
             else _create_login(cfg, obj, user) if cfg.profile_role and not obj.user_id else None)
    if login:
        sync_login(obj)          # (a trainer added as already exited gets a login that's off)

    # Verify the newly created row is inside the creator's scope.
    if not can_access_row(obj, user):
        db.session.rollback()
        abort(403, description="Record would fall outside your scope")

    audit.record(user, "create", cfg.model.__tablename__, obj.id, after=obj.to_dict())
    db.session.commit()
    out = _serialise(cfg, obj)
    if login:
        out["login"] = login
    return jsonify(out), 201


@bp.route("/<resource>/<uid>", methods=["PUT", "PATCH"])
@login_required
def update_resource(resource, uid):
    cfg = _cfg(resource)
    user = current_user()
    if cfg.locked_for(user.role):
        abort(403, description=LOCKED_MESSAGE)
    if not cfg.can_edit(user.role):
        abort(403, description="You cannot edit this record")

    obj = db.session.get(cfg.model, uid)
    if obj is None or getattr(obj, "is_deleted", False):
        abort(404)
    if not can_access_row(obj, user):
        abort(403, description="Outside your scope")
    guard_closed_year(obj, user)                    # a closed year's record stays as it is

    before = obj.to_dict()
    payload = request.get_json(silent=True) or {}
    from app.utils.masking import mask
    for k in cfg.masked_fields:
        if k in payload and payload[k] is not None and payload[k] == mask(getattr(obj, k)):
            payload = {kk: vv for kk, vv in payload.items() if kk != k}   # shown masked, sent back as-is
    for k, msg in cfg.locked_on_update.get(user.role, {}).items():
        if k in payload and str(_coerce(cfg.model, k, payload[k])) != str(getattr(obj, k)):
            abort(400, description=msg)
    for k, (in_use, msg) in cfg.locked_once_used.items():
        if k in payload and str(_coerce(cfg.model, k, payload[k])) != str(getattr(obj, k)) and in_use(obj):
            abort(400, description=msg)
    old = {k: getattr(obj, k, None) for k in cfg.writable}
    _check_choices(cfg, {k: _coerce(cfg.model, k, payload[k]) for k in cfg.choice_fields if k in payload}, obj)
    for k in cfg.writable:
        if k in payload:
            setattr(obj, k, _coerce(cfg.model, k, payload[k]))
    if cfg.manual_location:
        _set_manual_location(obj, payload)
    _missing_required(cfg, obj, payload)
    guard_closed_year(obj, user, creating=True)     # nor moved into a closed year
    if hasattr(obj, "updated_by"):
        obj.updated_by = user.id
    db.session.flush()

    if cfg.validate:
        err = cfg.validate(obj, user, False)
        if err:
            db.session.rollback()
            abort(400, description=err)

    if cfg.children:
        _write_children(cfg, obj, payload, user)
    if cfg.profile_role:
        _apply_profile(cfg, obj, payload, user)
    if cfg.on_saved:
        changed = {k for k in cfg.writable if str(getattr(obj, k, None)) != str(old[k])}
        cfg.on_saved(obj, user, False, changed)

    if not can_access_row(obj, user):
        db.session.rollback()
        abort(403, description="Edit would move record outside your scope")

    audit.record(user, "update", cfg.model.__tablename__, obj.id, before=before, after=obj.to_dict())
    db.session.commit()
    return jsonify(_serialise(cfg, obj))


@bp.delete("/<resource>/<uid>")
@login_required
def delete_resource(resource, uid):
    """An org admin deletes what they may add - a soft delete: the record is
    marked is_deleted and stays in the database, ready to restore. Nothing is
    ever removed. Everyone else: saved records can't be deleted."""
    cfg = _cfg(resource)
    user = current_user()
    if not cfg.can_delete(user.role):
        abort(403, description="Saved records can't be deleted. Edit the record to correct it.")
    obj = db.session.get(cfg.model, uid)
    if obj is None or getattr(obj, "is_deleted", False):
        abort(404)
    if not can_access_row(obj, user):
        abort(403, description="Outside your scope")
    blocker = DELETE_BLOCKERS.get(resource)
    if blocker and blocker[0](obj):
        abort(400, description=f"This {cfg.label.lower()} still has {blocker[1]} under it. "
                               "Delete or move those first.")
    before = obj.to_dict()
    obj.is_deleted = True
    obj.status = "deleted"
    if hasattr(obj, "updated_by"):
        obj.updated_by = user.id
    if cfg.profile_role:
        sync_login(obj)
    audit.record(user, "delete", cfg.model.__tablename__, obj.id, before=before)
    db.session.commit()
    return jsonify({"deleted": True, "id": str(obj.id)})
