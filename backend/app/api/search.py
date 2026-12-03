"""One search box over the places and people an admin looks after.

GET /api/search?q=<words>
    Districts, schools, labs, vocational trainers and principals whose name
    (or code: a district's code, a school's UDISE code, a trainer's mobile)
    matches - each scoped exactly like its own list (rbac/scope.py), so a
    district manager only finds what is in their districts. Names that start
    with the words come first. Each result says what it is and where it sits,
    so the page can open it on its own list.

For org admins and district managers (the Master Data search).
"""
from flask import Blueprint, abort, jsonify, request
from sqlalchemy import case, or_

from app.extensions import db
from app.models.geography import District, Principal, School, State
from app.models.lab import Lab, Trainer
from app.rbac import apply_scope, current_user, login_required
from app.rbac.roles import Role
from app.services.cache import cached_json

bp = Blueprint("search", __name__, url_prefix="/api/search")

ROLES = (Role.ORG_ADMIN.value, Role.DISTRICT_MANAGER.value)
MIN_LENGTH = 2
PER_KIND = 6       # results of each kind - enough to recognise the one meant


def _matches(model, user, term, name_col, *also):
    """The rows of `model` this user may see whose name (or another listed
    column) contains `term` - names that start with it first."""
    name = getattr(model, name_col)
    cols = [name, *(getattr(model, c) for c in also)]
    q = (db.session.query(model)
         .filter(model.is_deleted.is_(False), or_(*[c.ilike(f"%{term}%") for c in cols])))
    q = apply_scope(q, model, user)
    return q.order_by(case((name.ilike(f"{term}%"), 0), else_=1), name).limit(PER_KIND).all()


def _names(model, ids):
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {r.id: r for r in db.session.query(model).filter(model.id.in_(ids))}


@bp.get("")
@login_required
@cached_json("search", ttl=60)
def search():
    user = current_user()
    if user.role not in ROLES:
        abort(403, description="Search is for org admins and district managers.")
    term = " ".join((request.args.get("q") or "").split())[:80]
    if len(term) < MIN_LENGTH:
        return jsonify({"q": term, "results": []})
    # a literal % or _ typed in is searched for, not used as a wildcard
    term = term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")

    districts = _matches(District, user, term, "name", "code")
    schools = _matches(School, user, term, "name", "udise_code")
    labs = _matches(Lab, user, term, "name")
    trainers = _matches(Trainer, user, term, "full_name", "phone")
    principals = _matches(Principal, user, term, "full_name", "mobile")

    # where each one sits, for the line under its name
    school_of = _names(School, [s.id for s in schools] + [x.school_id for x in labs + trainers]
                       + [p.linked_school_id for p in principals])
    district_of = _names(District, [d.id for d in districts] + [s.district_id for s in school_of.values()])
    state_of = _names(State, [d.state_id for d in district_of.values()])
    lab_of = _names(Lab, [t.lab_id for t in trainers])

    def place(school_id):
        school = school_of.get(school_id)
        district = district_of.get(school.district_id) if school else None
        return school, district

    results = []
    for d in districts:
        state = state_of.get(d.state_id)
        results.append({"kind": "district", "id": str(d.id), "label": d.name,
                        "detail": state.name if state else None,
                        "state_id": str(d.state_id)})
    for s in schools:
        district = district_of.get(s.district_id)
        results.append({"kind": "school", "id": str(s.id), "label": s.name,
                        "detail": " · ".join(x for x in (district.name if district else None,
                                                          f"UDISE {s.udise_code}") if x),
                        "district_id": str(s.district_id)})
    for lab in labs:
        school, district = place(lab.school_id)
        results.append({"kind": "lab", "id": str(lab.id), "label": lab.name,
                        "detail": " · ".join(x.name for x in (school, district) if x) or None,
                        "school_id": str(lab.school_id),
                        "district_id": str(school.district_id) if school else None})
    for t in trainers:
        school, district = place(t.school_id)
        lab = lab_of.get(t.lab_id)
        results.append({"kind": "trainer", "id": str(t.id), "label": t.full_name,
                        "detail": " · ".join(x.name for x in (school, lab) if x) or None,
                        "exited": t.trainer_status == "exited",
                        "school_id": str(t.school_id) if t.school_id else None,
                        "district_id": str(school.district_id) if school else None})
    for p in principals:
        school, district = place(p.linked_school_id)
        results.append({"kind": "principal", "id": str(p.id), "label": p.full_name,
                        "detail": " · ".join(x.name for x in (school, district) if x) or None,
                        "school_id": str(p.linked_school_id) if p.linked_school_id else None,
                        "district_id": str(school.district_id) if school else None})
    return jsonify({"q": request.args.get("q", ""), "results": results})
