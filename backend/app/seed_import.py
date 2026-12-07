"""`flask import-seed`: load the clean seed workbook into one organisation.

The workbook is 'Abhiyudhya Seed Data - Clean.xlsx': sheets 1 State ... 8
Trainers, in that order, each needing the ones before it, and optionally
9 Principals and 10 District Managers. Every row goes through the same rules
as the admin's form (required fields, each resource's own checks, a login for
every trainer, principal and district manager), so what loads here could
have been typed in.

- A dry run unless --commit: everything is checked, nothing is kept.
- All or nothing: one problem anywhere and nothing is saved.
- Safe to rerun: a record already there (same name / UDISE code / email) is
  left as it is and counted as "already there".
- The new logins go to a new workbook next to the input, written only when
  the load is saved - the one place their passwords are ever shown.

--replace: the workbook becomes all there is. First everything of the
organisation is hidden - marked deleted (status 'replaced'), never removed -
except its set-up lists (state, districts, sectors, job roles, academic
years, curriculum), its org admins and department logins, and the audit
trail; the logins of its trainers, principals and district managers are
switched off. Then the workbook loads, in the same all-or-nothing go:
- a school whose UDISE code was hidden comes back, with the workbook's details
  (its old labs, students and the rest stay hidden);
- a login whose email was hidden comes back on, for the same person (same
  password), on their new record - only new people get new passwords;
- a trainer row with no school and lab keeps them where they were in the
  portal (the lab of the same sector at their school), with the job roles and
  date of joining they had.

--wipe: a fresh start, and the ONE exception to "nothing is ever deleted"
(the owner's decision of 07/12/2026, with an RDS snapshot and a backup file
taken first). Every record of the organisation is removed from the database -
schools, labs, people, their logins, everything entered, its notifications
and audit trail - except the organisation itself, its org admins (and the
super admin), and the system's set-up lists and curriculum, which the
portal's forms need. Then the workbook loads into the empty organisation in
the same all-or-nothing go, so nothing old is reused: every trainer,
principal and district manager gets a new login and password. A trainer row
with no school and lab still stays where the portal had them just before.
"""
import os
import re
from collections import OrderedDict
from datetime import date, datetime
from types import SimpleNamespace

from sqlalchemy import and_, func, or_, select
from werkzeug.exceptions import HTTPException

from app.extensions import db

SHEETS = ["1 State", "2 Districts", "3 Sectors", "4 Job Roles", "5 Academic Years", "6 Schools", "7 Labs", "8 Trainers"]
OPTIONAL_SHEETS = ["9 Principals", "10 District Managers"]

# what --replace leaves as it is: the set-up lists the workbook repeats (and
# adds to), the organisation itself and the audit trail
KEPT_TABLES = {"organisation", "state", "district", "sector", "job_role", "academic_year", "social_category",
               "curriculum_module", "curriculum_unit", "curriculum_session", "audit_log"}
REPLACED = "replaced"                # the status of what --replace hid (it is is_deleted too)
STAFF_LOGINS = ("VT", "PR", "DM")   # the logins it switches off; org admins and department logins stay
# what --wipe leaves: the organisation, the set-up lists and curriculum the
# forms need, and the logins that run the portal (everything else is removed)
WIPE_KEPT_TABLES = KEPT_TABLES - {"audit_log"}
WIPE_KEPT_ROLES = ("OA", "SA")
LOGIN_SHEETS = {"VT": "VT Logins", "PR": "Principal Logins", "DM": "District Manager Logins"}
ROLE_WORDS = {"VT": "trainer", "PR": "principal", "DM": "district manager"}
MOBILE = re.compile(r"^[6-9]\d{9}$")


class RowError(Exception):
    pass


def _read(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    missing = [s for s in SHEETS if s not in wb.sheetnames]
    if missing:
        raise RowError(f"The workbook has no sheet {', '.join(missing)} - is it the clean seed file?")
    out = {}
    for title in SHEETS + [s for s in OPTIONAL_SHEETS if s in wb.sheetnames]:
        it = wb[title].iter_rows(values_only=True)
        head = [re.sub(r"\s*\*$", "", str(h or "").strip()) for h in next(it, [])]
        out[title] = [(n, dict(zip(head, r))) for n, r in enumerate(it, start=2)
                      if any(c not in (None, "") for c in r)]
    return out


def _text(v):
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = re.sub(r"\s+", " ", str(v)).strip()
    return s or None


def _date(v, label):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.strptime(str(v).strip(), "%d/%m/%Y").date()
    except ValueError:
        raise RowError(f"{label} '{v}' isn't a date as DD/MM/YYYY.")


def _key(v):
    return (v or "").strip().lower()


class Loader:
    def __init__(self, org, actor, replace=False, wipe=False):
        from app.api.registry import REGISTRY
        self.org, self.actor, self.cfgs, self.replace, self.wipe = org, actor, REGISTRY, replace, wipe
        # what the audit trail records: the actor, without a notification per row
        self.counts = OrderedDict((s, {"created": 0, "brought back": 0, "already there": 0, "held back": 0})
                                  for s in SHEETS + OPTIONAL_SHEETS)
        self.errors = []
        self.logins = {role: [] for role in LOGIN_SHEETS}      # new logins, with their passwords
        self.kept = {role: 0 for role in LOGIN_SHEETS}         # logins back on, password unchanged
        self.hidden = OrderedDict()                            # --replace: table -> rows hidden
        self.wiped = OrderedDict()                             # --wipe: table -> rows removed
        self.before = {}                                       # --wipe: email -> where the trainer was

    # -- --wipe: remove everything first ---------------------------------------
    def wipe_everything(self):
        """Remove every record of the organisation from the database, except
        WIPE_KEPT_TABLES and its WIPE_KEPT_ROLES logins. Only inside the load's
        transaction: a dry run or a problem rolls it back with the rest. Where
        each trainer is goes into self.before first, for rows that don't say."""
        from app.api.admin import ENTITY_NAMES
        from app.services import audit
        self.remember_trainers()
        tables = db.metadata.tables
        going = {name: t for name, t in tables.items() if name not in WIPE_KEPT_TABLES}
        scopes = {}

        def scope(t):
            """The rows of `t` that go: the organisation's, or (a table without
            one) those hanging off rows that go."""
            if t.name not in scopes:
                c = t.c
                if t.name == "app_user":
                    scopes[t.name] = and_(c.organisation_id == self.org.id, c.role.notin_(WIPE_KEPT_ROLES))
                elif "organisation_id" in c:
                    scopes[t.name] = c.organisation_id == self.org.id
                else:
                    parents = [fk.parent.in_(select(fk.column).where(scope(fk.column.table)))
                               for fk in t.foreign_keys if fk.column.table.name in going]
                    if not parents:
                        raise RowError(f"--wipe doesn't know whose rows '{t.name}' holds - stopping.")
                    scopes[t.name] = or_(*parents)
            return scopes[t.name]

        # 1. links between rows that go, and from the kept org admins to them,
        #    are cut first, so the rows can go in any order the rest allows
        for t in going.values():
            links = sorted({fk.parent.name for fk in t.foreign_keys
                            if fk.parent.nullable and fk.column.table.name in going})
            if links:
                where = t.c.organisation_id == self.org.id if t.name == "app_user" else scope(t)
                db.session.execute(t.update().where(where).values({name: None for name in links}))
        # 2. then the rows, a table only once nothing left still needs it
        left = dict(going)
        while left:
            ready = [name for name in left
                     if not any(fk.column.table.name == name and not fk.parent.nullable
                                for other in left.values() if other.name != name for fk in other.foreign_keys)]
            if not ready:
                raise RowError("--wipe found tables that need each other: " + ", ".join(sorted(left)) + " - stopping.")
            for name in sorted(ready):
                t = left.pop(name)
                n = db.session.execute(t.delete().where(scope(t))).rowcount
                if n:
                    self.wiped[name] = n
        db.session.expire_all()
        total = sum(self.wiped.values())
        summary = ", ".join(f"{n} {ENTITY_NAMES.get(t, t.replace('_', ' '))}" for t, n in self.wiped.items())
        audit.record(self.actor, "delete", "organisation", self.org.id, tell_super_admin=False,
                     after={"name": f"{self.org.name}: {total} records removed by the data load (--wipe), "
                                    f"{datetime.utcnow():%d/%m/%Y}: {summary}"})

    def remember_trainers(self):
        """Where each trainer is now (their record at work, else their latest),
        by email - the --wipe stand-in for the records it is about to remove."""
        from app import models as M
        rank = lambda t: (t.is_deleted, t.trainer_status == "exited",   # noqa: E731
                          -(t.created_at.timestamp() if t.created_at else 0))
        best = {}
        for t in db.session.query(M.Trainer).filter(M.Trainer.organisation_id == self.org.id):
            email = _key(t.email)
            if email and (email not in best or rank(t) < rank(best[email])):
                best[email] = t
        self.before = {email: self.place(t) for email, t in best.items()}

    @staticmethod
    def place(t):
        """A trainer's place, as plain values that outlive their record."""
        from app import models as M
        school = db.session.get(M.School, t.school_id) if t.school_id else None
        lab = db.session.get(M.Lab, t.lab_id) if t.lab_id else None
        return SimpleNamespace(full_name=t.full_name, school_udise=school.udise_code if school else None,
                               lab_sector_id=lab.sector_id if lab else None, lab_name=lab.name if lab else None,
                               job_role_id_list=list(t.job_role_id_list), date_of_joining=t.date_of_joining)

    # -- --replace: hide everything first ------------------------------------
    def hide_everything(self):
        """Mark every record of the organisation deleted (status 'replaced')
        and switch its staff's logins off - one UPDATE per table, nothing
        removed. Only inside the load's transaction: a dry run or a problem
        rolls it back with the rest."""
        from app.api.admin import ENTITY_NAMES
        from app.services import audit
        now = datetime.utcnow()
        for table in sorted(db.metadata.tables.values(), key=lambda t: t.name):
            cols = table.c
            if table.name in KEPT_TABLES or "is_deleted" not in cols or "organisation_id" not in cols:
                continue
            where = [cols.organisation_id == self.org.id, cols.is_deleted.is_(False)]
            if table.name == "app_user":
                where.append(cols.role.in_(STAFF_LOGINS))
            values = {"is_deleted": True, "status": REPLACED}
            values.update({k: v for k, v in (("updated_at", now), ("updated_by", self.actor.id)) if k in cols})
            n = db.session.execute(table.update().where(*where).values(**values)).rowcount
            if n:
                self.hidden[table.name] = n
                what = ENTITY_NAMES.get(table.name, table.name.replace("_", " "))
                audit.record(self.actor, "delete", table.name, None, tell_super_admin=False,
                             after={"name": f"{n} x {what} - hidden by the data load (--replace), {now:%d/%m/%Y}"})
        db.session.expire_all()

    def was_hidden(self, obj):
        return self.replace and obj is not None and obj.is_deleted and obj.status == REPLACED

    def bring_back(self, resource, obj, values, location=None):
        """A record --replace hid, back with the workbook's details."""
        from app.api.resource import _missing_required, _set_manual_location
        from app.services import audit
        cfg = self.cfgs[resource]
        before = obj.to_dict()
        for k, v in values.items():
            setattr(obj, k, v)
        obj.is_deleted, obj.status, obj.updated_by = False, "active", self.actor.id
        try:
            if cfg.manual_location and location:
                _set_manual_location(obj, {"location_lat": location[0], "location_lng": location[1]})
            _missing_required(cfg, obj)
        except HTTPException as exc:
            raise RowError(exc.description)
        db.session.flush()
        if cfg.validate:
            err = cfg.validate(obj, self.actor, False)
            if err:
                raise RowError(err)
        audit.record(self.actor, "restore", cfg.model.__tablename__, obj.id, before=before, after=obj.to_dict(),
                     tell_super_admin=False)
        return "brought back"

    def login_to_reuse(self, email, role):
        """The hidden login of this email, to switch back on - or None when there
        is no login with it. Anyone else's login: a problem."""
        from app.models.user import User
        user = db.session.query(User).filter(User.email == email).first() if email else None
        if user is None:
            return None
        if self.was_hidden(user) and user.organisation_id == self.org.id:
            if user.role != role:
                raise RowError(f"The login {email} was a {ROLE_WORDS.get(user.role, user.role)}'s, not a "
                               f"{ROLE_WORDS[role]}'s - one email is one person's login.")
            return user
        raise RowError(f"A login with the email {email} already exists, but not as this organisation's {ROLE_WORDS[role]}.")

    def welcome_back(self, user, record, role, labs=None, districts=None, school_id=None):
        """Their login on again, on their new record: same email, same password."""
        from app.services import audit
        before = user.public_dict()
        user.is_deleted, user.status = False, "active"
        user.full_name = record.full_name
        user.phone = getattr(record, "phone", None) or getattr(record, "mobile", None) or user.phone
        user.school_id = school_id
        user.labs = labs or []
        user.districts = districts or []
        user.failed_attempts, user.locked_until, user.updated_by = 0, None, self.actor.id
        audit.record(self.actor, "restore", "app_user", user.id, before=before, after=user.public_dict(),
                     tell_super_admin=False)
        self.kept[role] += 1

    def placed_before(self, email):
        """Where a trainer was (see place()): for --replace the record it hid that
        was still at work, else the latest it hid, else their latest earlier
        record; for --wipe what remember_trainers() noted."""
        from app import models as M
        if not email:
            return None
        if self.wipe:
            return self.before.get(email)
        if not self.replace:
            return None
        rows = (db.session.query(M.Trainer)
                .filter(M.Trainer.organisation_id == self.org.id, func.lower(M.Trainer.email) == email,
                        M.Trainer.is_deleted.is_(True))
                .order_by(M.Trainer.created_at.desc()).all())
        rank = lambda t: (t.status != REPLACED, t.trainer_status == "exited")   # noqa: E731
        return self.place(min(rows, key=rank)) if rows else None

    # -- the form's rules, row by row (resource.create_resource without the request)
    def make(self, resource, values, location=None):
        from app.api.resource import _missing_required, _set_manual_location
        from app.api.users import LoginError, create_login_for
        from app.services import audit
        from app.services.academic_year import guard_closed_year

        cfg = self.cfgs[resource]
        obj = cfg.model(organisation_id=self.org.id, **values)
        try:
            if cfg.prepare:
                err = cfg.prepare(obj, self.actor)
                if err:
                    raise RowError(err)
            if cfg.manual_location and location:
                _set_manual_location(obj, {"location_lat": location[0], "location_lng": location[1]})
            _missing_required(cfg, obj)
            guard_closed_year(obj, self.actor, creating=True)
        except HTTPException as exc:
            raise RowError(exc.description)
        if hasattr(obj, "created_by"):
            obj.created_by = self.actor.id
        db.session.add(obj)
        db.session.flush()
        if cfg.validate:
            err = cfg.validate(obj, self.actor, True)
            if err:
                raise RowError(err)
        if cfg.on_saved:
            cfg.on_saved(obj, self.actor, True, None)
        login = None
        if cfg.profile_role and not obj.user_id:
            try:
                login = create_login_for(cfg.profile_role, obj, self.actor, tell_super_admin=False)
            except LoginError as exc:
                raise RowError(str(exc))
        audit.record(self.actor, "create", cfg.model.__tablename__, obj.id, after=obj.to_dict(),
                     tell_super_admin=False)
        return obj, login

    def row(self, sheet, n, fn):
        """One row inside its own savepoint, so a bad row is reported and the
        rest are still checked."""
        try:
            with db.session.begin_nested():
                made = fn()
            self.counts[sheet][{True: "created", False: "already there"}.get(made, made)] += 1
        except RowError as exc:
            self.errors.append(f"{sheet}, row {n}: {exc}")
        except Exception as exc:     # a database refusal: report it like the rest
            self.errors.append(f"{sheet}, row {n}: {exc.__class__.__name__}: {str(exc).splitlines()[0]}")

    def mine(self, model, *conds):
        return db.session.query(model).filter(model.organisation_id == self.org.id,
                                              model.is_deleted.is_(False), *conds)

    def named(self, model, name, *conds, attr="name"):
        return self.mine(model, func.lower(getattr(model, attr)) == _key(name), *conds).first()

    def need(self, found, what, value):
        if found is None:
            raise RowError(f"{what} '{value}' isn't in the portal or earlier in the workbook.")
        return found

    # -- the sheets ---------------------------------------------------------
    def load(self, data):
        from app import models as M

        for n, r in data["1 State"]:
            def state(r=r):
                if self.named(M.State, r.get("State name")):
                    return False
                self.make("states", {"name": _text(r.get("State name")), "code": _text(r.get("Code"))})
                return True
            self.row("1 State", n, state)

        for n, r in data["2 Districts"]:
            def district(r=r):
                st = self.need(self.named(M.State, r.get("State")), "State", r.get("State"))
                if self.named(M.District, r.get("District name"), M.District.state_id == st.id):
                    return False
                self.make("districts", {"name": _text(r.get("District name")), "code": _text(r.get("Code")),
                                        "state_id": st.id})
                return True
            self.row("2 Districts", n, district)

        for n, r in data["3 Sectors"]:
            def sector(r=r):
                code = _text(r.get("Code"))
                there = self.named(M.Sector, r.get("Sector name"))
                if there:
                    if self.replace and code and not there.code:   # a code the portal hadn't
                        there.code = code
                    return False
                self.make("sectors", {"name": _text(r.get("Sector name")), "code": code})
                return True
            self.row("3 Sectors", n, sector)

        def job_role(name, sector_id, band):
            return self.named(M.JobRole, name, M.JobRole.sector_id == sector_id, M.JobRole.class_band == band)

        for n, r in data["4 Job Roles"]:
            def role(r=r):
                sec = self.need(self.named(M.Sector, r.get("Sector")), "Sector", r.get("Sector"))
                band = _text(r.get("Class band"))
                if job_role(r.get("Job role name"), sec.id, band):
                    return False
                level = _text(r.get("NSQF level"))
                self.make("job-roles", {"name": _text(r.get("Job role name")), "sector_id": sec.id, "class_band": band,
                                        "qp_code": _text(r.get("QP code")), "nsqf_level": int(level) if level else None})
                return True
            self.row("4 Job Roles", n, role)

        for n, r in data["5 Academic Years"]:
            def year(r=r):
                label = _text(r.get("Label"))
                if self.named(M.AcademicYear, label, attr="label"):
                    return False
                # only one current year: if there is one already, it stays current
                current = _key(_text(r.get("Current"))) == "yes" and not self.mine(
                    M.AcademicYear, M.AcademicYear.is_current.is_(True)).first()
                self.make("academic-years", {"label": label, "is_current": current,
                                             "start_date": _date(r.get("Start date"), "Start date"),
                                             "end_date": _date(r.get("End date"), "End date")})
                return True
            self.row("5 Academic Years", n, year)

        for n, r in data["6 Schools"]:
            def school(r=r):
                code = _text(r.get("UDISE code"))
                code = code.zfill(11) if code and code.isdigit() else code
                there = db.session.query(M.School).filter(M.School.udise_code == code).first()
                if there:
                    if there.organisation_id != self.org.id:
                        raise RowError(f"UDISE code {code} belongs to a school in another organisation.")
                    if not self.was_hidden(there):
                        return False
                # the sheet names a district only: two of that name (in two
                # states) and it can't tell which - say so, never guess
                same = self.mine(M.District, func.lower(M.District.name) == _key(r.get("District"))).all()
                if len(same) > 1:
                    raise RowError(f"There are {len(same)} districts called '{r.get('District')}' (in different states) - "
                                   "keep one, then load again.")
                dist = self.need(same[0] if same else None, "District", r.get("District"))
                values = {
                    "name": _text(r.get("School name")), "udise_code": code, "district_id": dist.id,
                    "block": _text(r.get("Block")), "school_type": _text(r.get("School type")),
                    "board": _text(r.get("Board of school")), "address": _text(r.get("Full address")),
                    "email": (_text(r.get("Email")) or "").lower() or None, "phone": _text(r.get("Phone")),
                }
                location = (r.get("Latitude"), r.get("Longitude"))
                if there:   # hidden by --replace: back as the workbook has it, its principal loaded afresh
                    return self.bring_back("schools", there, {**values, "principal_id": None}, location)
                self.make("schools", values, location=location)
                return True
            self.row("6 Schools", n, school)

        def school_of(udise):
            code = _text(udise)
            code = code.zfill(11) if code and code.isdigit() else code
            return self.need(self.mine(M.School, M.School.udise_code == code).first(), "School with UDISE code", code)

        for n, r in data["7 Labs"]:
            def lab(r=r):
                sch = school_of(r.get("School UDISE code"))
                if self.named(M.Lab, r.get("Lab name"), M.Lab.school_id == sch.id):
                    return False
                sec = self.need(self.named(M.Sector, r.get("Trade / Sector")), "Sector", r.get("Trade / Sector"))
                ids = {}
                for col, band in (("Job role (Class 9-10)", "9-10"), ("Job role (Class 11-12)", "11-12")):
                    name = _text(r.get(col))
                    ids[band] = self.need(job_role(name, sec.id, band), f"{band} job role", name).id if name else None
                self.make("labs", {"name": _text(r.get("Lab name")), "school_id": sch.id, "sector_id": sec.id,
                                   "job_role_9_10_id": ids["9-10"], "job_role_11_12_id": ids["11-12"],
                                   "academic_year_of_setup": _text(r.get("AY of setup")),
                                   "curriculum_level": _text(r.get("Curriculum levels"))})
                return True
            self.row("7 Labs", n, lab)

        from app.models.user import User

        def lab_like(before, sch):
            """The lab of the same sector at their school, where the portal had them."""
            if before.lab_sector_id is None:
                raise RowError(f"{before.full_name} had no lab in the portal - give their school's UDISE code and lab.")
            labs = self.mine(M.Lab, M.Lab.school_id == sch.id, M.Lab.sector_id == before.lab_sector_id).all()
            if len(labs) > 1:   # two of a sector at one school: the one of the same name
                labs = [lab for lab in labs if _key(lab.name) == _key(before.lab_name)] or labs[:0]
            if not labs:
                sector = db.session.get(M.Sector, before.lab_sector_id)
                raise RowError(f"{before.full_name} was on the {sector.name if sector else ''} lab at {sch.name} in the "
                               "portal, and the workbook has no such lab there - give their school's UDISE code and lab.")
            return labs[0]

        for n, r in data["8 Trainers"]:
            def trainer(r=r):
                email = (_text(r.get("Email")) or "").lower()
                if self.mine(M.Trainer, func.lower(M.Trainer.email) == email).first():
                    return False
                before = self.placed_before(email)
                # no school and lab: where the portal had them (--replace / --wipe)
                if not _text(r.get("School UDISE code")) and not _text(r.get("Lab")):
                    if before is None or before.school_udise is None:
                        if _key(r.get("If not in the portal")) == "hold back":
                            return "held back"
                        raise RowError("Give the school's UDISE code and the lab - this trainer isn't in the portal "
                                       "to stay where they are.")
                    sch = school_of(before.school_udise)
                    lab = lab_like(before, sch)
                else:
                    sch = school_of(r.get("School UDISE code"))
                    lab = self.need(self.named(M.Lab, r.get("Lab"), M.Lab.school_id == sch.id), "Lab", r.get("Lab"))
                reuse = self.login_to_reuse(email, "VT")
                taught = {}
                for jr_id in (lab.job_role_9_10_id, lab.job_role_11_12_id):
                    jr = db.session.get(M.JobRole, jr_id) if jr_id else None
                    if jr:
                        taught[_key(jr.name)] = jr.id
                names = [s for s in re.split(r"\s*;\s*", _text(r.get("Job role(s) taught")) or "") if s]
                wrong = [s for s in names if _key(s) not in taught]
                if wrong:
                    raise RowError(f"'{'; '.join(wrong)}' isn't a job role of {lab.name} at {sch.name}.")
                role_ids = [str(taught[_key(s)]) for s in names]
                if not role_ids and before is not None:   # what they taught, where this lab teaches it
                    role_ids = [i for i in before.job_role_id_list if i in {str(x) for x in taught.values()}]
                joined = _date(r.get("Date of joining (DD/MM/YYYY)"), "Date of joining")
                obj, login = self.make("trainers", {
                    "full_name": _text(r.get("Full name")), "gender": _text(r.get("Gender")), "email": email or None,
                    "phone": re.sub(r"\D", "", _text(r.get("Mobile")) or "") or None,
                    "school_id": sch.id, "lab_id": lab.id,
                    "job_role_ids": ",".join(role_ids) or None,
                    "date_of_joining": joined or (before.date_of_joining if before is not None else None),
                    "father_name": _text(r.get("Father's name")),
                    "trainer_status": "active",
                    "user_id": reuse.id if reuse else None,
                })
                if reuse:
                    self.welcome_back(reuse, obj, "VT", labs=[lab], school_id=sch.id)
                if login:
                    district = db.session.get(M.District, sch.district_id)
                    self.logins["VT"].append({"Full name": obj.full_name, "Username (email)": login["username"],
                                              "One-time password": login["password"], "Mobile": obj.phone,
                                              "School name": sch.name, "School UDISE code": sch.udise_code,
                                              "District": district.name if district else None, "Lab": lab.name,
                                              "Candidate's code": _text(r.get("Candidate's code"))})
                return True
            self.row("8 Trainers", n, trainer)

        for n, r in data.get("9 Principals", []):
            def principal(r=r):
                email = (_text(r.get("Email")) or "").lower()
                sch = school_of(r.get("School UDISE code"))
                if self.mine(M.Principal, func.lower(M.Principal.email) == email,
                             M.Principal.linked_school_id == sch.id).first():
                    return False
                reuse = self.login_to_reuse(email, "PR")
                obj, login = self.make("principals", {
                    "full_name": _text(r.get("Full name")), "gender": _text(r.get("Gender")), "email": email or None,
                    "mobile": re.sub(r"\D", "", _text(r.get("Mobile")) or "") or None,
                    "linked_school_id": sch.id, "designation": _text(r.get("Designation")),
                    "user_id": reuse.id if reuse else None,
                })
                if reuse:
                    self.welcome_back(reuse, obj, "PR", school_id=sch.id)
                if login:
                    district = db.session.get(M.District, sch.district_id)
                    self.logins["PR"].append({"Full name": obj.full_name, "Username (email)": login["username"],
                                              "One-time password": login["password"], "Mobile": obj.mobile,
                                              "School name": sch.name, "School UDISE code": sch.udise_code,
                                              "District": district.name if district else None})
                return True
            self.row("9 Principals", n, principal)

        for n, r in data.get("10 District Managers", []):
            def manager(r=r):
                from app.api.users import LoginError, create_login_for
                email = (_text(r.get("Email")) or "").lower()
                if self.mine(User, func.lower(User.email) == email, User.role == "DM").first():
                    return False
                name, phone = _text(r.get("Full name")), re.sub(r"\D", "", _text(r.get("Mobile")) or "")
                missing = [label for label, v in (("Full name", name), ("Email", email), ("Mobile", phone)) if not v]
                if missing:
                    raise RowError("Please fill in: " + ", ".join(missing) + ".")
                if not MOBILE.match(phone):
                    raise RowError("Mobile number must be 10 digits starting 6-9.")
                districts = []
                for place in [s for s in re.split(r"\s*;\s*", _text(r.get("Districts")) or "") if s]:
                    same = self.mine(M.District, func.lower(M.District.name) == _key(place)).all()
                    if len(same) > 1:
                        raise RowError(f"There are {len(same)} districts called '{place}' (in different states).")
                    districts.append(self.need(same[0] if same else None, "District", place))
                if not districts:
                    raise RowError("Give the district(s) they look after, separated by ';'.")
                person = SimpleNamespace(organisation_id=self.org.id, full_name=name, email=email, phone=phone, user_id=None)
                reuse = self.login_to_reuse(email, "DM")
                if reuse:
                    self.welcome_back(reuse, person, "DM", districts=districts)
                    return True
                try:
                    login = create_login_for("DM", person, self.actor, tell_super_admin=False)
                except LoginError as exc:
                    raise RowError(str(exc))
                db.session.get(User, person.user_id).districts = districts
                self.logins["DM"].append({"Full name": name, "Username (email)": login["username"],
                                          "One-time password": login["password"], "Mobile": phone,
                                          "Districts": ", ".join(d.name for d in districts)})
                return True
            self.row("10 District Managers", n, manager)


def write_logins(logins, path, org):
    """The new logins' passwords - confidential, shown only here. One sheet per
    kind: trainers, principals, district managers."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    total = sum(len(rows) for rows in logins.values())
    wb = openpyxl.Workbook()
    info = wb.active
    info.title = "Read me"
    for i, line in enumerate([
        f"{org.name} - new logins (CONFIDENTIAL)",
        f"{total} logins made by `flask import-seed` on {datetime.now():%d/%m/%Y %H:%M}. The username is the person's email.",
        "Each person signs in at the portal with their email and this password, and sets their own at first sign-in.",
        "Share each login with its person only, privately. Don't email or forward this file; delete copies once shared.",
        "A lost password: an Org Admin resets it from the portal's Users page.",
    ], start=1):
        info.cell(row=i, column=1, value=line).font = Font(name="Arial", size=12 if i == 1 else 10, bold=i == 1)
    info.column_dimensions["A"].width = 120
    for role, rows in logins.items():
        if not rows:
            continue
        ws = wb.create_sheet(LOGIN_SHEETS[role])
        cols = ["S.No"] + list(rows[0].keys())
        for c, name in enumerate(cols, start=1):
            cell = ws.cell(row=1, column=c, value=name)
            cell.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F2A44")
            ws.column_dimensions[cell.column_letter].width = 22 if name != "S.No" else 6
        for i, row in enumerate(rows, start=1):
            for c, name in enumerate(cols, start=1):
                cell = ws.cell(row=i + 1, column=c, value=i if name == "S.No" else row[name])
                cell.font = Font(name="Arial", size=10)
                cell.number_format = "@"
        ws.freeze_panes = "A2"
    wb.save(path)


def run_import(path, org_code, by_email, commit, echo, replace=False, wipe=False):
    from app.models.organisation import Organisation
    from app.models.user import User

    if replace and wipe:
        raise RowError("--replace and --wipe don't go together: --wipe removes everything, --replace hides it.")
    org = db.session.query(Organisation).filter(func.lower(Organisation.org_code) == _key(org_code)).first()
    if not org:
        raise RowError(f"No organisation with the code {org_code}.")
    actor = db.session.query(User).filter(User.email == _key(by_email), User.is_deleted.is_(False)).first()
    if not actor or not (actor.role == "SA" or (actor.role == "OA" and actor.organisation_id == org.id)):
        raise RowError(f"{by_email} must be this organisation's Org Admin (or the Super Admin): "
                       "the records are created in their name.")
    data = _read(path)
    loader = Loader(org, actor, replace=replace, wipe=wipe)
    if replace:
        loader.hide_everything()
    if wipe:
        loader.wipe_everything()
    loader.load(data)
    if (replace or wipe) and not any(loader.counts["6 Schools"][k] for k in ("created", "brought back")):
        loader.errors.append(f"6 Schools: no school would be left - {'--replace' if replace else '--wipe'} "
                             "clears everything first, so the workbook must bring the schools.")

    echo(f"{'Loading' if commit else 'Dry run (nothing is saved)'}: {os.path.basename(path)} -> {org.name}")
    if replace or wipe:
        from app.api.admin import ENTITY_NAMES
    if replace:
        echo("First, everything already there is hidden (--replace): marked deleted, never removed.")
        for table, n in loader.hidden.items():
            echo(f"  {ENTITY_NAMES.get(table, table.replace('_', ' ')):<34} {n:>6} hidden")
        echo("Then the workbook:")
    if wipe:
        kept = db.session.query(User).filter(User.organisation_id == org.id, User.role.in_(WIPE_KEPT_ROLES)).count()
        echo("First, everything of the organisation is REMOVED (--wipe) - only the backups will have it:")
        for table, n in loader.wiped.items():
            echo(f"  {ENTITY_NAMES.get(table, table.replace('_', ' ')):<34} {n:>6} removed")
        echo(f"  Kept: the organisation, its {kept} Org Admin login(s), the Super Admin, the set-up lists "
             "and the curriculum.")
        echo("Then the workbook:")
    for sheet, c in loader.counts.items():
        if sheet in OPTIONAL_SHEETS and sheet not in data:
            continue
        back = f"   {c['brought back']:>4} brought back" if replace else ""
        held = f"   {c['held back']:>4} held back (not in the portal)" if c["held back"] else ""
        echo(f"  {sheet:<20} {c['created']:>4} to add{back}   {c['already there']:>4} already there{held}")
    if any(loader.kept.values()):
        echo("Logins switched back on (same email, same password): "
             + ", ".join(f"{n} {ROLE_WORDS[role]}s" for role, n in loader.kept.items() if n))
    if loader.errors:
        db.session.rollback()
        echo(f"\n{len(loader.errors)} problem(s) - nothing was saved:")
        for e in loader.errors:
            echo(f"  - {e}")
        return False
    if not commit:
        db.session.rollback()
        echo("\nNo problems. Run again with --commit to load it.")
        return True

    # the logins file is written first and kept only if the load is saved:
    # a password is never lost, and never handed out for a login that isn't there
    out = None
    made = sum(len(rows) for rows in loader.logins.values())
    if made:
        folder = os.path.dirname(os.path.abspath(path))
        out = os.path.join(folder, f"Abhiyudhya Logins - {datetime.now():%Y-%m-%d %H%M}.xlsx")
        partial = out + ".partial"
        write_logins(loader.logins, partial, org)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        if out:
            os.remove(partial)
        raise
    if out:
        os.replace(partial, out)
    from app.services.cache import bump
    bump([org.id])
    echo("\nSaved.")
    if out:
        echo(f"New logins ({made}: " + ", ".join(f"{len(rows)} {ROLE_WORDS[role]}s" for role, rows in loader.logins.items()
                                               if rows) + f"): {out}")
    else:
        echo("No new logins.")
    return True
