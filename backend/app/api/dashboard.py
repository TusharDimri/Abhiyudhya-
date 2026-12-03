"""Role-scoped dashboards + rollups - spec Part 5.20."""
from datetime import date, timedelta

from flask import Blueprint, abort, jsonify, request
from sqlalchemy import func, or_

from app.extensions import db
from app.models.geography import District, School
from app.models.student import Assessment, Student
from app.models.lab import Lab, Trainer
from app.models.operations import (ClassAttendance, DailyAttendance, PrincipalIssue, VTIssue, GuestLecture, FieldVisit,
                                   LabEquipment, EquipmentMaintenance)
from app.models.internship import OJTPlacement, DailyDiary
from app.rbac import login_required, current_user, apply_scope
from app.services.cache import cached_json

bp = Blueprint("dashboard", __name__, url_prefix="/api/dashboard")

# metric -> (model, date column) for time-based dashboards/reports
TIME_METRICS = {
    "attendance": (DailyAttendance, "date"),
    "guest-lectures": (GuestLecture, "reporting_date"),
    "field-visits": (FieldVisit, "reporting_date"),
    "diaries": (DailyDiary, "date"),
    "students": (Student, "date_of_enrolment"),
}


def _parse_date(s):
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        return None


def _range():
    return _parse_date(request.args.get("date_from")), _parse_date(request.args.get("date_to"))


def _apply_range(q, model, col_name):
    """Filter a query by the request's date range on the given date column."""
    df, dt = _range()
    col = getattr(model, col_name, None)
    if col is None:
        return q
    if df:
        q = q.filter(col >= df)
    if dt:
        q = q.filter(col <= dt)
    return q


def _scoped(q, model, user):
    """apply_scope + (for Super Admin) an optional organisation slice."""
    q = apply_scope(q, model, user)
    oid = request.args.get("organisation_id")
    if oid and user.role == "SA" and hasattr(model, "organisation_id"):
        q = q.filter(model.organisation_id == oid)
    return q


def _count(model, user, date_col=None):
    q = db.session.query(func.count(model.id)).select_from(model)
    if hasattr(model, "is_deleted"):
        q = q.filter(model.is_deleted.is_(False))
    q = _scoped(q, model, user)
    if date_col:
        q = _apply_range(q, model, date_col)
    return q.scalar() or 0


def _status_count(model, user, col, val, negate=False):
    column = getattr(model, col)
    cond = column != val if negate else column == val
    q = db.session.query(func.count(model.id)).filter(model.is_deleted.is_(False), cond)
    return _scoped(q, model, user).scalar() or 0


def _equipment_under_repair(user):
    """Lab equipment with a maintenance report still open (Reported / Under Progress)."""
    open_report = (db.session.query(EquipmentMaintenance.id)
                   .filter(EquipmentMaintenance.equipment_id == LabEquipment.id,
                           EquipmentMaintenance.is_deleted.is_(False),
                           EquipmentMaintenance.maintenance_status != "Resolved").exists())
    q = db.session.query(func.count(LabEquipment.id)).filter(LabEquipment.is_deleted.is_(False), open_report)
    return _scoped(q, LabEquipment, user).scalar() or 0


@bp.get("/summary")
@login_required
@cached_json("summary", ttl=120)
def summary():
    """Role-tailored KPI cards. Each role sees only what's relevant to it."""
    user = current_user()
    role = user.role

    # every possible metric, computed lazily by key
    M = {
        "schools": lambda: {"key": "schools", "label": "Schools", "value": _count(School, user), "icon": "school"},
        "labs": lambda: {"key": "labs", "label": "Labs", "value": _count(Lab, user), "icon": "flask"},
        "trainers": lambda: {"key": "trainers", "label": "Trainers", "value": _count(Trainer, user), "icon": "user"},
        "students": lambda: {"key": "students", "label": "Students", "value": _count(Student, user, "date_of_enrolment"), "icon": "users"},
        "pending_verification": lambda: {"key": "pending_verification", "label": "Pending Verification", "value": _status_count(Student, user, "verification_status", "pending"), "icon": "clock"},
        "attendance": lambda: {"key": "attendance", "label": "Attendance Entries", "value": _count(DailyAttendance, user, "date"), "icon": "calendar"},
        "guest_lectures": lambda: {"key": "guest_lectures", "label": "Guest Lectures", "value": _count(GuestLecture, user, "reporting_date"), "icon": "mic"},
        "field_visits": lambda: {"key": "field_visits", "label": "Field Visits", "value": _count(FieldVisit, user, "reporting_date"), "icon": "map"},
        "open_issues": lambda: {"key": "open_issues", "label": "Open Issues", "value": _status_count(VTIssue, user, "workflow_status", "open"), "icon": "alert"},
        "pending_endorsement": lambda: {"key": "pending_endorsement", "label": "Daily Attendance to Verify", "value": _status_count(DailyAttendance, user, "endorsement_status", "submitted"), "icon": "clock"},
        "my_open_issues": lambda: {"key": "my_open_issues", "label": "My Open Issues", "value": _status_count(PrincipalIssue, user, "workflow_status", "resolved", negate=True), "icon": "alert"},
        "class_pending_endorsement": lambda: {"key": "class_pending_endorsement", "label": "Class Attendance to Verify", "value": _status_count(ClassAttendance, user, "endorsement_status", "submitted"), "icon": "clock"},
        "endorsed": lambda: {"key": "endorsed", "label": "Verified Attendance", "value": _status_count(DailyAttendance, user, "endorsement_status", "endorsed"), "icon": "check"},
        "diaries": lambda: {"key": "diaries", "label": "Diary Entries", "value": _count(DailyDiary, user, "date"), "icon": "book"},
        "placements": lambda: {"key": "placements", "label": "Students Placed", "value": _status_count(OJTPlacement, user, "placement_placed", True), "icon": "briefcase"},
        "issues_resolved": lambda: {"key": "issues_resolved", "label": "VT Issues Resolved", "value": _status_count(VTIssue, user, "workflow_status", "resolved"), "icon": "check"},
        "pending_issues_action": lambda: {"key": "pending_issues_action", "label": "VT Issues Needing Action", "value": _status_count(VTIssue, user, "workflow_status", "open"), "icon": "alert"},
        # a district manager's: trainers' issues (above) and principals' issues
        "pr_issues_action": lambda: {"key": "pr_issues_action", "label": "Principal Issues Needing Action", "value": _status_count(PrincipalIssue, user, "workflow_status", "open"), "icon": "alert"},
        # a department login's: the other lists it reads
        "class_attendance": lambda: {"key": "class_attendance", "label": "Class Attendance Entries", "value": _count(ClassAttendance, user, "date"), "icon": "clock"},
        "assessments": lambda: {"key": "assessments", "label": "Assessments", "value": _count(Assessment, user, "date"), "icon": "book"},
        "equipment": lambda: {"key": "equipment", "label": "Lab Equipment", "value": _count(LabEquipment, user), "icon": "flask"},
        "equipment_under_repair": lambda: {"key": "equipment_under_repair", "label": "Equipment Under Repair", "value": _equipment_under_repair(user), "icon": "alert"},
        "pr_issues_resolved": lambda: {"key": "pr_issues_resolved", "label": "Principal Issues Resolved", "value": _status_count(PrincipalIssue, user, "workflow_status", "resolved"), "icon": "check"},
    }

    # relevant card sets per role (spec Part 5.20 - role-scoped dashboards)
    ROLE_CARDS = {
        "SA": ["schools", "labs", "trainers", "students", "attendance", "guest_lectures", "field_visits", "open_issues", "endorsed", "placements"],
        "OA": ["schools", "labs", "trainers", "students", "pending_verification", "attendance", "guest_lectures", "field_visits", "open_issues", "placements"],
        "DM": ["schools", "labs", "trainers", "students", "pending_verification", "attendance", "pending_issues_action", "issues_resolved",
               "pr_issues_action", "pr_issues_resolved", "endorsed", "field_visits"],
        "DEPT": ["students", "attendance", "endorsed", "class_attendance", "assessments", "placements",
                 "field_visits", "guest_lectures", "equipment", "equipment_under_repair"],
        "PR": ["pending_endorsement", "class_pending_endorsement", "endorsed", "students", "trainers", "attendance", "guest_lectures", "field_visits", "my_open_issues"],
        "VT": ["students", "pending_verification", "attendance", "pending_endorsement", "guest_lectures", "field_visits", "open_issues"],
    }
    keys = ROLE_CARDS.get(role, ROLE_CARDS["OA"])
    return jsonify({"cards": [M[k]() for k in keys if k in M]})


@bp.get("/timeseries")
@login_required
@cached_json("timeseries", ttl=120)
def timeseries():
    """Daily counts for a metric over the selected date range (line chart)."""
    user = current_user()
    metric = request.args.get("metric", "attendance")
    if metric not in TIME_METRICS:
        return jsonify({"data": [], "metric": metric})
    model, col = TIME_METRICS[metric]
    date_col = getattr(model, col)
    q = db.session.query(func.date(date_col).label("d"), func.count(model.id)).filter(
        model.is_deleted.is_(False), date_col.isnot(None)
    )
    q = _scoped(q, model, user)
    q = _apply_range(q, model, col).group_by(func.date(date_col)).order_by(func.date(date_col))
    rows = [{"date": str(d), "count": c} for d, c in q.all()]
    return jsonify({"data": rows, "metric": metric})


@bp.get("/attendance-by-activity")
@login_required
@cached_json("attendance_by_activity", ttl=120)
def attendance_by_activity():
    user = current_user()
    q = db.session.query(
        DailyAttendance.activity_type, func.count(DailyAttendance.id)
    ).filter(DailyAttendance.is_deleted.is_(False))
    q = _scoped(q, DailyAttendance, user)
    q = _apply_range(q, DailyAttendance, "date").group_by(DailyAttendance.activity_type)
    rows = [{"activity": (a or "unspecified"), "count": c} for a, c in q.all()]
    return jsonify({"data": rows})


@bp.get("/students-by-school")
@login_required
@cached_json("students_by_school", ttl=120)
def students_by_school():
    user = current_user()
    q = db.session.query(School.name, func.count(Student.id)).select_from(Student).join(
        School, School.id == Student.school_id
    ).filter(Student.is_deleted.is_(False))
    q = _scoped(q, Student, user).group_by(School.name).order_by(func.count(Student.id).desc())
    rows = [{"school": n, "count": c} for n, c in q.limit(12).all()]
    return jsonify({"data": rows})


@bp.get("/students-by-verification")
@login_required
@cached_json("students_by_verification", ttl=120)
def students_by_verification():
    """Distribution across pending / verified / rejected (status palette donut)."""
    user = current_user()
    q = db.session.query(Student.verification_status, func.count(Student.id)).filter(
        Student.is_deleted.is_(False)
    )
    q = _scoped(q, Student, user)
    q = _apply_range(q, Student, "date_of_enrolment").group_by(Student.verification_status)
    rows = [{"status": (s or "pending"), "count": c} for s, c in q.all()]
    return jsonify({"data": rows})


@bp.get("/endorsement-status")
@login_required
@cached_json("endorsement_status", ttl=120)
def endorsement_status():
    """Attendance endorsement funnel: submitted / endorsed / returned."""
    user = current_user()
    q = db.session.query(DailyAttendance.endorsement_status, func.count(DailyAttendance.id)).filter(
        DailyAttendance.is_deleted.is_(False)
    )
    q = _scoped(q, DailyAttendance, user)
    q = _apply_range(q, DailyAttendance, "date").group_by(DailyAttendance.endorsement_status)
    rows = [{"status": (s or "submitted"), "count": c} for s, c in q.all()]
    return jsonify({"data": rows})


# ------------------------------------------------ place by place (OA, DM)
# How each district - or each school of one district - is doing, side by side,
# so an admin sees where to act. Every figure is scoped like the lists it
# opens, and counted the same way.
PLACE_ROLES = ("OA", "DM")
ACTIVE_WEEK = 7      # "marked attendance in the last 7 days"
SILENT_DAYS = 3      # "no attendance in the last 3 days"
SILENT_LISTED = 50   # named in the list (the page shows a few, the rest on request)
OPEN = ("open",)     # waiting for action - what the issue lists' "Open" filter shows


def _active_trainer():
    return or_(Trainer.trainer_status.is_(None), Trainer.trainer_status != "exited")


def _by_place(user, level, district, model, school_col, measure, *conds, via_lab=False):
    """{district or school id: measure} over the rows of `model` this user may
    see, placed by the school each belongs to."""
    key = School.district_id if level == "district" else School.id
    q = db.session.query(key, measure).select_from(model)
    if via_lab:     # a VT issue carries its lab; the lab, its school
        q = q.join(Lab, Lab.id == model.lab_id)
    q = q.join(School, School.id == school_col).filter(School.is_deleted.is_(False), *conds)
    if hasattr(model, "is_deleted"):
        q = q.filter(model.is_deleted.is_(False))
    if district is not None:
        q = q.filter(School.district_id == district.id)
    return dict(_scoped(q, model, user).group_by(key).all())


def _place_roles(user):
    if user.role not in PLACE_ROLES:
        abort(403, description="For org admins and district managers.")


@bp.get("/breakdown")
@login_required
@cached_json("breakdown", ttl=120)
def breakdown():
    """One row per district (?district_id=: per school of that district; and
    straight to schools when there is only one district). Each row: schools,
    labs, active trainers, students studying, students waiting for
    verification, trainers who marked attendance in the last 7 days, open VT
    and principal issues."""
    user = current_user()
    _place_roles(user)
    districts = (_scoped(db.session.query(District).filter(District.is_deleted.is_(False)), District, user)
                 .order_by(District.name).all())
    wanted = request.args.get("district_id")
    district = None
    if wanted:
        district = next((d for d in districts if str(d.id) == wanted), None)
        if district is None:
            abort(404)
    elif len(districts) == 1:
        district = districts[0]
    level = "school" if district else "district"

    if level == "district":
        places = [(d.id, d.name) for d in districts]
        schools = dict(_scoped(db.session.query(School.district_id, func.count(School.id))
                               .filter(School.is_deleted.is_(False)), School, user)
                       .group_by(School.district_id).all())
    else:
        places = [(s.id, s.name) for s in _scoped(
            db.session.query(School).filter(School.is_deleted.is_(False), School.district_id == district.id),
            School, user).order_by(School.name)]
        schools = None

    week = date.today() - timedelta(days=ACTIVE_WEEK - 1)
    active_ids = db.session.query(Trainer.id).filter(Trainer.is_deleted.is_(False), _active_trainer())
    at = (user, level, district)
    figures = {
        "labs": _by_place(*at, Lab, Lab.school_id, func.count(Lab.id)),
        "trainers": _by_place(*at, Trainer, Trainer.school_id, func.count(Trainer.id), _active_trainer()),
        "students": _by_place(*at, Student, Student.school_id, func.count(Student.id),
                              Student.enrolment_status == "Studying"),
        "pending": _by_place(*at, Student, Student.school_id, func.count(Student.id),
                             Student.verification_status == "pending"),
        "marked": _by_place(*at, DailyAttendance, DailyAttendance.school_id,
                            func.count(func.distinct(DailyAttendance.trainer_id)),
                            DailyAttendance.date >= week, DailyAttendance.trainer_id.in_(active_ids)),
        "vt_issues": _by_place(*at, VTIssue, Lab.school_id, func.count(VTIssue.id),
                               VTIssue.workflow_status.in_(OPEN), via_lab=True),
        "pr_issues": _by_place(*at, PrincipalIssue, PrincipalIssue.school_id, func.count(PrincipalIssue.id),
                               PrincipalIssue.workflow_status.in_(OPEN)),
    }
    if schools is not None:
        figures["schools"] = schools

    rows = [{"id": str(pid), "name": name, **{k: v.get(pid, 0) for k, v in figures.items()}}
            for pid, name in places]
    totals = {k: sum(r[k] for r in rows) for k in figures}
    return jsonify({
        "level": level,
        "district": {"id": str(district.id), "name": district.name} if district else None,
        # an org admin looking at one district's schools can go back to all districts
        "can_go_back": bool(district) and len(districts) > 1,
        "week_from": week.isoformat(),
        "rows": rows,
        "totals": totals,
    })


@bp.get("/silent-trainers")
@login_required
@cached_json("silent_trainers", ttl=120)
def silent_trainers():
    """Active trainers with no daily attendance in the last 3 days (or none
    ever), the longest silent first - who to call."""
    user = current_user()
    _place_roles(user)
    since = date.today() - timedelta(days=SILENT_DAYS - 1)
    last = (db.session.query(DailyAttendance.trainer_id.label("trainer_id"),
                             func.max(DailyAttendance.date).label("last_marked"))
            .filter(DailyAttendance.is_deleted.is_(False))
            .group_by(DailyAttendance.trainer_id).subquery())
    q = (db.session.query(Trainer, last.c.last_marked)
         .outerjoin(last, last.c.trainer_id == Trainer.id)
         .filter(Trainer.is_deleted.is_(False), _active_trainer(),
                 or_(last.c.last_marked.is_(None), last.c.last_marked < since)))
    q = _scoped(q, Trainer, user)
    total = q.count()
    found = q.order_by(last.c.last_marked.asc().nullsfirst(), Trainer.full_name).limit(SILENT_LISTED).all()
    school_of = {s.id: s for s in db.session.query(School).filter(
        School.id.in_({t.school_id for t, _ in found if t.school_id} or {None}))}
    district_of = {d.id: d for d in db.session.query(District).filter(
        District.id.in_({s.district_id for s in school_of.values()} or {None}))}
    rows = []
    for t, last_marked in found:
        school = school_of.get(t.school_id)
        district = district_of.get(school.district_id) if school else None
        rows.append({
            "id": str(t.id), "name": t.full_name, "phone": t.phone,
            "school_id": str(t.school_id) if t.school_id else None, "school_name": school.name if school else None,
            "district_id": str(district.id) if district else None, "district_name": district.name if district else None,
            "last_marked": last_marked.isoformat() if last_marked else None,
        })
    return jsonify({"days": SILENT_DAYS, "since": since.isoformat(), "total": total, "rows": rows})
