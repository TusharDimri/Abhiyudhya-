"""Daily-entry behaviour: every activity branch, class marking, cascades.

The competitor's app asks a trainer for one thing and fills the rest in; these
tests pin the two halves of that - the branch fields actually persist, and the
rules behind the dropdowns are enforced server-side, not just in the UI.
"""
import os
from datetime import date, timedelta

import pytest

os.environ["TESTING"] = "1"

from app import create_app  # noqa: E402
from app.config import TestConfig  # noqa: E402
from app.extensions import db  # noqa: E402
from tests.conftest import reset_schema  # noqa: E402
from app.models.organisation import Organisation  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.geography import State, District, School  # noqa: E402
from app.models.masters import AcademicYear, Sector, JobRole  # noqa: E402
from app.models.lab import Lab, Module, Unit, Session, Trainer  # noqa: E402
from app.models.student import Student  # noqa: E402
from app.models.operations import DailyAttendance, AttendanceStudentMark  # noqa: E402


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        reset_schema()
        yield app
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def world(app):
    """One org, one school, one lab with two job-role slots, a 9A/9B class."""
    org = Organisation(name="Org", org_code="ORG")
    db.session.add(org)
    db.session.flush()
    db.session.add(AcademicYear(organisation_id=org.id, label="2025-26", is_current=True))
    st = State(organisation_id=org.id, name="S")
    db.session.add(st)
    db.session.flush()
    dis = District(organisation_id=org.id, state_id=st.id, name="D")
    db.session.add(dis)
    db.session.flush()
    school = School(organisation_id=org.id, district_id=dis.id, name="Sch", udise_code="U1")
    sector = Sector(organisation_id=org.id, name="IT")
    db.session.add_all([school, sector])
    db.session.flush()
    jr_low = JobRole(organisation_id=org.id, name="DDEO", sector_id=sector.id, class_band="9-10")
    jr_high = JobRole(organisation_id=org.id, name="JSD", sector_id=sector.id, class_band="11-12")
    db.session.add_all([jr_low, jr_high])
    db.session.flush()
    lab = Lab(organisation_id=org.id, name="Lab", school_id=school.id, sector_id=sector.id,
              job_role_9_10_id=jr_low.id, job_role_11_12_id=jr_high.id,
              sections_9="A,B", sections_10="A", sections_11="A", sections_12="A")
    db.session.add(lab)
    db.session.flush()

    mod = Module(organisation_id=org.id, job_role_id=jr_low.id, name="M1", module_type="Vocational")
    db.session.add(mod)
    db.session.flush()
    unit = Unit(organisation_id=org.id, module_id=mod.id, name="U1")
    db.session.add(unit)
    db.session.flush()
    db.session.add(Session(organisation_id=org.id, unit_id=unit.id, name="S1"))

    students = []
    for i, sec in enumerate(["A", "A", "B"]):
        s = Student(organisation_id=org.id, school_id=school.id, lab_id=lab.id,
                    job_role_id=jr_low.id, class_grade="9", section=sec,
                    roll_number=f"9{sec}-{i}", first_name=f"Stu{i}")
        students.append(s)
    db.session.add_all(students)

    vt = User(organisation_id=org.id, full_name="VT", email="vt@x.com", role="VT", school_id=school.id)
    vt.set_password("Password@123")
    db.session.add(vt)
    db.session.flush()
    vt.labs.append(lab)
    db.session.add(Trainer(organisation_id=org.id, full_name="VT", school_id=school.id,
                           lab_id=lab.id, job_role_ids=str(jr_low.id), user_id=vt.id))
    db.session.commit()
    return {
        "org": org, "school": school, "lab": lab, "jr_low": jr_low, "jr_high": jr_high,
        "module": mod, "unit": unit, "students": students,
    }


def _login(client, email="vt@x.com"):
    r = client.post("/api/auth/login", json={"email": email, "password": "Password@123"})
    assert r.status_code == 200, r.get_json()
    return {"Authorization": f"Bearer {r.get_json()['access_token']}"}


# ---------------------------------------------------------------- bootstrap
def test_bootstrap_ships_lab_sections_and_enums(client, world):
    h = _login(client)
    boot = client.get("/api/meta/bootstrap", headers=h).get_json()

    lab = next(l for l in boot["options"]["labs"] if l["value"] == str(world["lab"].id))
    assert lab["sections"]["9"] == ["A", "B"], "section dropdowns read from the lab"
    assert lab["job_role_9_10_id"] == str(world["jr_low"].id)
    assert lab["job_role_11_12_id"] == str(world["jr_high"].id)

    # the sub-issue cascade is served, not hardcoded in the client
    subs = boot["enums"]["issue_sub"]["Lab-Room/Infrastructure"]
    assert {o["value"] for o in subs} == {
        "Maintenance Required", "Only Single Room Allotted - MSFC",
        "Room Condition Repair Needed", "Room Not Allotted",
    }
    assert boot["my_scope"]["profile"]["school_id"] == str(world["school"].id)


# --------------------------------------------------------------- attendance
# The trainer's own daily attendance and their class attendance are both
# marked at the school: the sealed location must be within 1 km of it.
MUMBAI = {"lat": 19.0760, "lng": 72.8777}          # ~120 km from the school
NEARBY = {"lat": 18.5276, "lng": 73.8567}          # ~800 m north of it


def _school_located(world):
    from app.models.geo import point_wkt
    world["school"].location = point_wkt(18.5204, 73.8567)   # PUNE, as sealed by _save
    db.session.commit()


def _vt_attendance(**extra):
    return {"lab_id": None, "date": date.today().isoformat(), "attendance_time": "09:05",
            "details": "Reached early", **extra}


def _day(world, **extra):
    return _vt_attendance(lab_id=str(world["lab"].id), **extra)


def test_trainer_marks_attendance_at_the_school(client, world):
    _school_located(world)
    r = _save(client, "/api/attendance", _day(world))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["attendance_time"] == "09:05:00"
    assert body["distance_from_school_m"] == 0
    assert body["trainer_name"] == "VT"
    assert body["endorsement_status"] == "submitted"   # the Principal endorses it next
    assert body["school_id"] == str(world["school"].id)


def test_saved_records_cannot_be_deleted_by_anyone(client, world):
    _school_located(world)
    rid = _save(client, "/api/attendance", _day(world)).get_json()["id"]
    sa = User(full_name="SA", email="sa@x.com", role="SA")
    sa.set_password("Password@123")
    db.session.add(sa)
    db.session.commit()
    for email in ("vt@x.com", "sa@x.com"):
        r = client.delete(f"/api/attendance/{rid}", headers=_as(client, email))
        assert r.status_code == 403 and "can't be deleted" in r.get_json()["message"]
    assert client.get(f"/api/attendance/{rid}", headers=_login(client)).status_code == 200


def test_a_student_is_never_deleted_only_marked_as_left(client, world, principal):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    sid = str(world["students"][0].id)
    for email in ("vt@x.com", "pr@x.com", "oa@x.com"):
        r = client.delete(f"/api/students/{sid}", headers=_as(client, email))
        assert r.status_code == 403, email
    assert db.session.get(Student, sid).is_deleted is False
    # the way out is marking them as left - they stay on record
    r = client.post(f"/api/promotion/students/{sid}/status", headers=_as(client, "vt@x.com"),
                    json={"enrolment_status": "Dropped Out", "reason": "Family moved"})
    assert r.status_code == 200, r.get_json()
    assert client.get(f"/api/students/{sid}", headers=_as(client, "oa@x.com")).status_code == 200


def test_within_a_kilometre_is_fine(client, world):
    _school_located(world)
    r = _save(client, "/api/attendance", _day(world), **NEARBY)
    assert r.status_code == 201, r.get_json()
    assert 700 < r.get_json()["distance_from_school_m"] < 900


def test_far_from_the_school_is_saved_with_the_real_distance(client, world):
    """However far away, attendance is saved - with how far it really was, for
    the reviewers to see (Pune to Mumbai: about 120 km)."""
    _school_located(world)
    r = _save(client, "/api/attendance", _day(world), **MUMBAI)
    assert r.status_code == 201, r.get_json()
    assert 110_000 < r.get_json()["distance_from_school_m"] < 130_000


def test_school_must_have_a_location(client, world):
    r = _save(client, "/api/attendance", _day(world))
    assert r.status_code == 400
    assert "location hasn't been set up" in r.get_json()["message"]


def test_attendance_twice_a_day_and_only_for_today(client, world):
    _school_located(world)
    first = _save(client, "/api/attendance", _day(world))
    assert first.status_code == 201 and first.get_json()["punch"] == "in"
    second = _save(client, "/api/attendance", _day(world))
    assert second.status_code == 201 and second.get_json()["punch"] == "out"
    third = _save(client, "/api/attendance", _day(world))
    assert third.status_code == 400
    assert "Punch In and Punch Out are both marked" in third.get_json()["message"]
    # the server decides which one it is - not what the form sends
    db.session.query(DailyAttendance).update({"is_deleted": True})
    db.session.commit()
    sent = _save(client, "/api/attendance", _day(world, punch="out"))
    assert sent.status_code == 201 and sent.get_json()["punch"] == "in"
    # (a day either side is allowed - the server runs on UTC)
    earlier = _save(client, "/api/attendance", _day(world, date=(date.today() - timedelta(days=3)).isoformat()))
    assert earlier.status_code == 400
    assert "only be marked for today" in earlier.get_json()["message"]
    # and a day in a year that has ended is refused as well
    assert _save(client, "/api/attendance", _day(world, date="2026-01-05")).status_code == 400


def test_attendance_needs_a_location(client, world):
    _school_located(world)
    r = _save(client, "/api/attendance", _day(world), fix=None)
    assert r.status_code == 400
    assert "Detect My Location" in r.get_json()["message"]


# --------------------------------------------------------- class attendance
def _class(world, **extra):
    return {"lab_id": str(world["lab"].id), "date": date.today().isoformat(), "time": "11:30",
            "class_grade": "9", "sections": "A,B", "activity": "Practical: typing speed drill",
            "comment": "Two computers down", **extra}


def test_class_attendance_with_students(client, world):
    _school_located(world)
    a, b, c = (str(s.id) for s in world["students"])
    marks = [{"student_id": a, "present": True}, {"student_id": b, "present": True},
             {"student_id": c, "present": False}]
    r = _save(client, "/api/class-attendance", _class(world, student_marks=marks))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["attended"] == "2 of 3"
    assert body["job_role_id"] == str(world["jr_low"].id)   # follows the class
    assert body["distance_from_school_m"] == 0
    assert body["time"] == "11:30:00"


@pytest.mark.parametrize("change, message", [
    ({"activity": " "}, "activity"),
    ({"class_grade": None}, "class"),
])
def test_class_attendance_required_answers(client, world, change, message):
    _school_located(world)
    r = _save(client, "/api/class-attendance", _class(world, **change))
    assert r.status_code == 400
    assert message in r.get_json()["message"]


def test_class_attendance_far_away_is_saved_with_the_real_distance(client, world):
    _school_located(world)
    r = _save(client, "/api/class-attendance", _class(world), **MUMBAI)
    assert r.status_code == 201, r.get_json()
    assert 110_000 < r.get_json()["distance_from_school_m"] < 130_000


# ---------------------------------------------------------- school location
SCHOOL_CONTACT = {"board": "CBSE", "email": "school@example.com", "phone": "020 2345 6789"}


def test_a_new_school_has_its_board_email_and_phone(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _as(client, "oa@x.com")
    base = {"name": "New School", "udise_code": "27999999998", "district_id": str(world["school"].district_id),
            "school_type": "Co-education", "address": "Main Road", "location_lat": 18.6, "location_lng": 73.9}
    r = client.post("/api/schools", headers=h, json=base)
    assert r.status_code == 400
    assert all(w in r.get_json()["message"] for w in ("Board of school", "Email", "Phone"))
    for bad in ({"board": "State Board"}, {"email": "not-an-email"}, {"phone": "12345"}):
        r = client.post("/api/schools", headers=h, json={**base, **SCHOOL_CONTACT, **bad})
        assert r.status_code == 400, bad
    r = client.post("/api/schools", headers=h, json={**base, **SCHOOL_CONTACT})
    assert r.status_code == 201, r.get_json()
    assert (r.get_json()["board"], r.get_json()["phone"]) == ("CBSE", "02023456789")
    boards = client.get("/api/meta/bootstrap", headers=h).get_json()["enums"]["school_boards"]
    assert boards == [{"value": "CBSE", "label": "CBSE"}, {"value": "RamNagar", "label": "Ramnagar Board"}]
    # a board no longer offered can't be picked for a school ...
    assert client.post("/api/schools", headers=h, json={**base, **SCHOOL_CONTACT, "udise_code": "27999999997",
                                                        "board": "PM Shri"}).status_code == 400
    # ... but a school that already has one keeps it through other edits
    sid = r.get_json()["id"]
    db.session.get(School, sid).board = "UK Board"
    db.session.commit()
    r = client.patch(f"/api/schools/{sid}", headers=h, json={"block": "Haveli"})
    assert r.status_code == 200 and r.get_json()["board"] == "UK Board", r.get_json()
    assert client.patch(f"/api/schools/{sid}", headers=h, json={"board": "Samagra Shiksha"}).status_code == 400


def test_admin_adds_a_principal_with_just_the_basics_and_a_prabhari(client, world):
    """Name, mobile, gender, email and the school's UDISE code - that's all the
    admin gives; the Vocational Prabhari is optional. The principal fills in
    the rest (posting, the Prabhari too) on their profile."""
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _as(client, "oa@x.com")
    basics = {"full_name": "Asha Kulkarni", "mobile": "9876543210", "gender": "Female",
              "email": "asha.pr@x.com", "linked_school_id": str(world["school"].id)}
    r = client.post("/api/principals", headers=h, json={**basics, "linked_school_id": None})
    assert r.status_code == 400 and "UDISE code" in r.get_json()["message"]
    # a Prabhari begun needs a name and a mobile, and real contact details
    for bad in ({"vocational_prabhari_mobile": "9876501234"},
                {"vocational_prabhari_name": "R. Patil", "vocational_prabhari_mobile": "123"},
                {"vocational_prabhari_name": "R. Patil", "vocational_prabhari_mobile": "9876501234",
                 "vocational_prabhari_email": "nope"}):
        r = client.post("/api/principals", headers=_as(client, "oa@x.com"), json={**basics, **bad})
        assert r.status_code == 400, (bad, r.get_json())
    prabhari = {"vocational_prabhari_name": "R. Patil", "vocational_prabhari_mobile": "9876501234",
                "vocational_prabhari_email": "patil@x.com"}
    r = client.post("/api/principals", headers=_as(client, "oa@x.com"), json={**basics, **prabhari})
    assert r.status_code == 201, r.get_json()
    login = r.get_json()["login"]
    assert login["username"] == "asha.pr@x.com"

    # the principal: the Prabhari on their profile, and their posting to fill in
    from flask import g
    g.pop("current_user", None)                       # switch who is logged in (see _as)
    t = client.post("/api/auth/login", json={"email": "asha.pr@x.com", "password": login["password"]}).get_json()
    ph = {"Authorization": f"Bearer {t['access_token']}"}
    me = client.get("/api/profile", headers=ph).get_json()
    assert me["vocational_prabhari_name"] == "R. Patil" and me["date_of_joining"] is None
    assert client.patch("/api/profile", headers=ph, json={"appointment_nature": "Regular"}).status_code == 400  # needs the date
    r = client.patch("/api/profile", headers=ph, json={"date_of_joining": "2024-06-15", "appointment_nature": "Regular",
                                                      "vocational_prabhari_mobile": "9123456780"})
    assert r.status_code == 200, r.get_json()
    assert (r.get_json()["date_of_joining"], r.get_json()["vocational_prabhari_mobile"]) == ("2024-06-15", "9123456780")


def test_admin_sets_a_schools_location(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    sa = User(full_name="SA", email="sa@x.com", role="SA")
    sa.set_password("Password@123")
    db.session.add_all([oa, sa])
    db.session.commit()
    # an org admin gives the location when adding the school, and can correct it later
    oa_h = _login(client, email="oa@x.com")
    made = client.post("/api/schools", headers=oa_h, json={
        "name": "New School", "udise_code": "27999999999", "location_lat": 18.6, "location_lng": 73.9})
    assert made.status_code == 400 and "district" in made.get_json()["message"]
    made = client.post("/api/schools", headers=oa_h, json={
        "name": "New School", "udise_code": "27999999999", "district_id": str(world["school"].district_id),
        "school_type": "Co-education", "address": "Main Road", **SCHOOL_CONTACT,
        "location_lat": 18.6, "location_lng": 73.9})
    assert made.status_code == 201, made.get_json()
    assert (made.get_json()["location_lat"], made.get_json()["location_lng"]) == (18.6, 73.9)
    fixed = client.patch(f"/api/schools/{made.get_json()['id']}", headers=oa_h,
                         json={"phone": "02011112222", "location_lat": 18.61, "location_lng": 73.91})
    assert fixed.status_code == 200, fixed.get_json()
    assert (fixed.get_json()["location_lat"], fixed.get_json()["location_lng"]) == (18.61, 73.91)
    # the super admin only reads: they don't change it either
    h = _as(client, "sa@x.com")
    url = f"/api/schools/{world['school'].id}"
    assert client.patch(url, headers=h, json={"location_lat": 18.5204, "location_lng": 73.8567}).status_code == 403


# ------------------------------------------------------------- students etc.
def test_students_can_be_added_in_classes_9_to_12(client, world):
    h = _login(client)
    base = {"school_id": str(world["school"].id), "lab_id": str(world["lab"].id), "first_name": "Joiner"}
    assert client.post("/api/students", headers=h, json={**base, "class_grade": "10"}).status_code == 201
    r = client.post("/api/students", headers=h, json={**base, "class_grade": "8"})
    assert r.status_code == 400
    assert "Class must be 9, 10, 11 or 12" in r.get_json()["message"]


def _new_student(world):
    return {
        "school_id": str(world["school"].id), "lab_id": str(world["lab"].id),
        "class_grade": "9", "section": "A", "first_name": "New", "last_name": "Kid",
    }


def test_trainer_adds_students(client, world):
    r = client.post("/api/students", headers=_login(client), json=_new_student(world))
    assert r.status_code == 201, r.get_json()


# One login per test: the fixture's app context outlives each request, so the
# user cached on `g` would otherwise carry over from one login to the next.
@pytest.mark.parametrize("role", ["OA", "DM", "PR"])
def test_other_roles_only_view_students(client, world, role):
    """Students are registered by their trainer; other roles only view them."""
    u = User(organisation_id=world["org"].id, full_name=role, email=f"{role.lower()}@x.com",
             role=role, school_id=world["school"].id)
    u.set_password("Password@123")
    db.session.add(u)
    db.session.commit()

    h = _login(client, email=f"{role.lower()}@x.com")
    assert client.post("/api/students", headers=h, json=_new_student(world)).status_code == 403
    assert client.get("/api/students", headers=h).status_code == 200


def test_roster_filter_accepts_several_sections(client, world):
    h = _login(client)
    both = client.get(f"/api/students?lab_id={world['lab'].id}&class_grade=9&section=A,B", headers=h)
    assert both.get_json()["pagination"]["total"] == 3
    one = client.get(f"/api/students?lab_id={world['lab'].id}&class_grade=9&section=B", headers=h)
    assert one.get_json()["pagination"]["total"] == 1


def test_sessions_can_be_listed_by_module(client, world):
    h = _login(client)
    r = client.get(f"/api/sessions?module_id={world['module'].id}", headers=h)
    assert r.status_code == 200
    assert [s["name"] for s in r.get_json()["data"]] == ["S1"]


def _trainer_body(world, **extra):
    return {"full_name": "A Trainer", "gender": "Female", "email": "a.trainer@x.com", "phone": "9876500001",
            "school_id": str(world["school"].id), "lab_id": str(world["lab"].id),
            "job_role_ids": str(world["jr_low"].id), "date_of_joining": "2024-06-15", **extra}


def test_admin_form_needs_the_required_fields(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _login(client, "oa@x.com")
    r = client.post("/api/trainers", headers=h, json={"full_name": "Half Done", "school_id": str(world["school"].id)})
    assert r.status_code == 400
    assert r.get_json()["message"].startswith("Please fill in:") and "Job role(s)" in r.get_json()["message"]
    assert "VTP" not in r.get_json()["message"]     # filled in for them
    # a district needs its state (the database insists - now with a message, not a crash)
    r = client.post("/api/districts", headers=h, json={"name": "No State"})
    assert r.status_code == 400 and "State" in r.get_json()["message"]
    # an org admin doesn't make logins in Users & Access (they come with the trainer / principal) ...
    r = client.post("/api/users", headers=h, json={"role": "VT", "full_name": "V", "email": "v@x.com", "password": "Password1"})
    assert r.status_code == 403



DM_ADDS = ("schools", "labs", "principals", "trainers")


def test_district_manager_adds_schools_people_and_labs_in_their_district_only(client, world):
    """A district manager adds schools, principals, labs and trainers - in
    their own district only: the pickers hold only theirs, and anything
    pointed elsewhere is refused. Once saved, they change none of it."""
    org, home = world["org"], world["school"]
    own = db.session.get(District, home.district_id)
    other = District(organisation_id=org.id, state_id=own.state_id, name="Elsewhere")
    db.session.add(other)
    db.session.flush()
    away = School(organisation_id=org.id, district_id=other.id, name="Away", udise_code="U2")
    db.session.add(away)
    db.session.flush()
    away_lab = Lab(organisation_id=org.id, name="Away Lab", school_id=away.id, sector_id=world["lab"].sector_id,
                   job_role_9_10_id=world["jr_low"].id, job_role_11_12_id=world["jr_high"].id)
    dm = User(organisation_id=org.id, full_name="DM", email="dm@x.com", role="DM")
    dm.set_password("Password@123")
    dm.districts.append(own)
    db.session.add_all([away_lab, dm])
    db.session.commit()
    h = _as(client, "dm@x.com")
    boot = client.get("/api/meta/bootstrap", headers=h).get_json()
    res = boot["resources"]
    for added in DM_ADDS:
        assert res[added]["can_write"] is True and res[added]["can_edit"] is False, added
    assert not any(v["can_write"] for k, v in res.items() if k not in DM_ADDS)
    assert [o["value"] for o in boot["options"]["districts"]] == [str(own.id)]
    assert [o["value"] for o in boot["options"]["schools"]] == [str(home.id)]
    assert client.get(f"/api/labs?school_id={away.id}", headers=h).get_json()["data"] == []

    # a school: in their district, not another
    school = {"name": "DM School", "udise_code": "05999999991", "address": "Main Road",
              "location_lat": 29.6, "location_lng": 79.6, **SCHOOL_CONTACT}
    assert client.post("/api/schools", headers=h, json={**school, "district_id": str(other.id)}).status_code == 403
    r = client.post("/api/schools", headers=h, json={**school, "district_id": str(own.id)})
    assert r.status_code == 201, r.get_json()
    # a lab: at a school of theirs
    lab = {"name": "DM Lab", "sector_id": str(world["lab"].sector_id), "job_role_9_10_id": str(world["jr_low"].id),
           "academic_year_of_setup": "2025-26"}
    assert client.post("/api/labs", headers=h, json={**lab, "school_id": str(away.id)}).status_code == 403
    r = client.post("/api/labs", headers=h, json={**lab, "school_id": str(home.id)})
    assert r.status_code == 201, r.get_json()
    # a principal: of a school of theirs
    pr = {"full_name": "DM Principal", "mobile": "9876543219", "gender": "Male", "email": "dm.pr@x.com"}
    assert client.post("/api/principals", headers=h, json={**pr, "linked_school_id": str(away.id)}).status_code == 403
    r = client.post("/api/principals", headers=h, json={**pr, "linked_school_id": str(home.id)})
    assert r.status_code == 201 and r.get_json()["login"]["username"] == "dm.pr@x.com", r.get_json()
    # a trainer: at a school of theirs, in a lab at that school
    vt = dict(job_role_ids=str(world["jr_high"].id))
    assert client.post("/api/trainers", headers=h, json=_trainer_body(
        world, **vt, email="away.vt@x.com", school_id=str(away.id), lab_id=str(away_lab.id))).status_code == 403
    r = client.post("/api/trainers", headers=h, json=_trainer_body(world, **vt, email="mixed.vt@x.com",
                                                                     lab_id=str(away_lab.id)))
    assert r.status_code == 400 and "lab at this trainer's school" in r.get_json()["message"]
    r = client.post("/api/trainers", headers=h, json=_trainer_body(world, **vt, email="dm.vt@x.com"))
    assert r.status_code == 201 and r.get_json()["login"]["username"] == "dm.vt@x.com", r.get_json()
    # ... and changes nothing once saved
    assert client.patch(f"/api/schools/{home.id}", headers=h, json={"phone": "020-1"}).status_code == 403
    assert client.patch(f"/api/trainers/{r.get_json()['id']}", headers=h, json={"phone": "9876500009"}).status_code == 403


def test_district_manager_reads_the_rest_and_has_no_user_admin(client, world):
    dm = User(organisation_id=world["org"].id, full_name="DM", email="dm@x.com", role="DM")
    dm.set_password("Password@123")
    db.session.add(dm)
    db.session.commit()
    h = _as(client, "dm@x.com")
    res = client.get("/api/meta/bootstrap", headers=h).get_json()["resources"]
    for master in ("districts", "job-roles", "sectors"):
        if master in res:
            assert res[master]["can_write"] is False and res[master]["can_edit"] is False, master
    # no Users & Access (nor the audit log)
    assert client.get("/api/users", headers=h).status_code == 403
    assert client.post("/api/users", headers=h, json={"role": "VT", "full_name": "V", "email": "v@x.com",
                                                      "password": "Password1"}).status_code == 403
    assert client.get("/api/admin/audit-logs", headers=h).status_code == 403
    # ... adds nothing but schools, labs and their people, nor promotes students
    assert all(v["can_write"] is False for k, v in res.items() if k not in DM_ADDS)
    assert client.post("/api/issues", headers=h, json={"details": "x"}).status_code == 403
    assert client.get("/api/promotion/options", headers=h).status_code == 403
    # ... nor verifies students (the org admin does)
    sid = str(world["students"][0].id)
    assert client.post(f"/api/workflow/students/{sid}/verify", headers=h,
                       json={"verification_status": "verified"}).status_code == 403


def test_older_notification_links_still_open_the_record(client, world):
    """A notification keeps the link it was made with, and links have changed
    shape (`_open`/`_act`, then `focus`; no school picked). Whatever is
    stored, an admin is handed a link that opens the right list, on the
    record's organisation / district / school, at the record."""
    from app.models.misc import Notification
    from app.models.geography import District
    school, student = world["school"], world["students"][0]
    student.verification_status = "verified"          # since the notice went out
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    dm = User(organisation_id=world["org"].id, full_name="DM", email="dm@x.com", role="DM")
    sa = User(full_name="SA", email="sa@x.com", role="SA")
    for u in (oa, dm, sa):
        u.set_password("Password@123")
    dm.districts.append(db.session.get(District, school.district_id))
    db.session.add_all([oa, dm, sa])
    db.session.flush()
    old = f"/app/students?tab=verify&_open={student.id}&_act=verify"     # an older link: no school, old keys
    for u in (oa, dm, sa):
        db.session.add(Notification(organisation_id=world["org"].id, user_id=u.id, title="A student to verify",
                                    category="verification", link=old, is_read=False))
    db.session.add(Notification(organisation_id=world["org"].id, user_id=sa.id, title="School added",
                                category="admin", link=f"/app/schools?focus={school.id}", is_read=False))
    db.session.commit()

    def links(email):
        return [n["link"] for n in _mine(client, email)["data"]]
    at_school = (f"_school={school.id}", f"_district={school.district_id}", f"focus={student.id}")
    oa_link = links("oa@x.com")[0]
    assert all(p in oa_link for p in at_school) and "_open" not in oa_link and "_act" not in oa_link
    assert "tab=view" in oa_link                       # verified since: not on the Verify tab any more
    dm_link = links("dm@x.com")[0]
    assert all(p in dm_link for p in at_school) and "tab=" not in dm_link   # no tabs on their Students page
    sa_links = links("sa@x.com")
    assert all(f"_org={world['org'].id}" in l for l in sa_links)
    assert any(f"_district={school.district_id}" in l and f"focus={school.id}" in l for l in sa_links)  # schools: a district
    # ... and the list opens on it
    r = client.get(f"/api/students?school_id={school.id}&page_size=1&focus={student.id}", headers=_as(client, "dm@x.com"))
    assert r.get_json()["focus"]["found"] is True


def test_issue_resolved_by_one_admin_is_closed_for_both(client, world, principal, principal_record):
    from app.models.geography import District
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    dm = User(organisation_id=world["org"].id, full_name="Dev DM", email="dm@x.com", role="DM")
    for u in (oa, dm):
        u.set_password("Password@123")
    dm.districts.append(db.session.get(District, world["school"].district_id))
    db.session.add_all([oa, dm])
    db.session.commit()
    issue = client.post("/api/principal-issues", headers=_as(client, "pr@x.com"), json={
        "reporting_date": date.today().isoformat(), "details": "Lab door broken"}).get_json()
    # both the org admin and the district's manager hear of it
    for email in ("oa@x.com", "dm@x.com"):
        box = _mine(client, email)
        assert box["unread"] == 1 and f"focus={issue['id']}" in box["data"][0]["link"], email
    # the district manager resolves it
    r = client.post(f"/api/workflow/principal-issues/{issue['id']}/transition", headers=_as(client, "dm@x.com"),
                    json={"workflow_status": "resolved", "resolution_note": "Carpenter fixed it"})
    assert r.status_code == 200, r.get_json()
    # ... so the org admin's notification now says so, and waits for nobody
    oa_box = _mine(client, "oa@x.com")
    n = oa_box["data"][0]
    assert oa_box["unread"] == 0 and n["title"].startswith("Resolved") and "Dev DM" in n["body"]
    assert "workflow_status=resolved" in n["link"]
    # the org admin can't resolve it a second time over the top
    again = client.post(f"/api/workflow/principal-issues/{issue['id']}/transition", headers=_as(client, "oa@x.com"),
                        json={"workflow_status": "resolved", "resolution_note": "x"})
    assert again.status_code == 409
    # and the principal hears it's done
    assert any(x["title"] == "Your issue has been resolved" for x in _mine(client, "pr@x.com")["data"])


def test_super_admin_reads_everything_and_adds_organisations(client, world, principal):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    sa = User(full_name="SA", email="sa@x.com", role="SA")
    for u in (oa, sa):
        u.set_password("Password@123")
    db.session.add_all([oa, sa])
    db.session.commit()
    h = _as(client, "sa@x.com")
    res = client.get("/api/meta/bootstrap", headers=h).get_json()["resources"]
    assert res["organisations"]["can_write"] is True
    assert not any(v["can_write"] for k, v in res.items() if k != "organisations")      # everything else: read only
    assert client.post("/api/equipment", headers=h, json=_equipment(world)).status_code == 403

    # a new organisation comes with its org admin's login (after the review, on screen)
    r = client.post("/api/organisations", headers=h, json={"name": "New Org", "org_code": "NEW-1",
                                                           "admin_full_name": "Asha Rao", "admin_email": "asha@new.org"})
    assert r.status_code == 201, r.get_json()
    login = r.get_json()["login"]
    assert login["username"] == "asha@new.org" and login["name"] == "Asha Rao"
    assert client.post("/api/auth/login", json={"email": "asha@new.org", "password": login["password"]}).status_code == 200
    assert client.post("/api/organisations", headers=_as(client, "sa@x.com"),
                       json={"name": "No Admin", "org_code": "NEW-2"}).status_code == 400

    # Users & Access: org admins only, and only their passwords reset
    h = _as(client, "sa@x.com")
    listed = client.get("/api/users", headers=h).get_json()
    assert {u["role"] for u in listed["data"]} == {"OA"} and listed["can_create"] == []
    assert client.patch(f"/api/users/{oa.id}", headers=h, json={"status": "disabled"}).status_code == 403
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    assert client.post(f"/api/users/{vt.id}/reset-password", headers=h, json={"new_password": "Newpass123"}).status_code == 403

    # what org admins do reaches the super admin's bell and audit log - not what others do
    _as(client, "vt@x.com")
    _endorsable(client, world, "daily")                                   # a trainer's work: not for them
    school = client.post("/api/schools", headers=_as(client, "oa@x.com"), json={
        "name": "Org Admin's School", "udise_code": "27111111111", "district_id": str(world["school"].district_id),
        "school_type": "Co-education", "address": "Main Road", **SCHOOL_CONTACT,
        "location_lat": 18.6, "location_lng": 73.9}).get_json()
    box = client.get("/api/me/notifications?page_size=50", headers=_as(client, "sa@x.com")).get_json()
    added = [n for n in box["data"] if "school" in n["title"]]
    assert added and f"focus={school['id']}" in added[0]["link"] and f"_org={world['org'].id}" in added[0]["link"]
    assert not any(n["category"] == "attendance" for n in box["data"])
    log = client.get("/api/admin/audit-logs", headers=_as(client, "sa@x.com")).get_json()["data"]
    assert log and all(r["actor_role"] == "OA" or r["entity"] == "app_user" for r in log)
    # ... and the one thing they do in Users & Access: reset an org admin's password
    r = client.post(f"/api/users/{oa.id}/reset-password", headers=_as(client, "sa@x.com"), json={"new_password": "Newpass123"})
    assert r.status_code == 200


def test_a_list_opens_on_the_page_holding_the_focused_record(client, world):
    """A notification's `focus` - the list comes back on the page that holds it."""
    h = _login(client)
    ids = [r["id"] for r in client.get("/api/students?page_size=50", headers=h).get_json()["data"]]
    last = ids[-1]
    r = client.get(f"/api/students?page_size=1&focus={last}", headers=h).get_json()
    assert r["focus"] == {"id": last, "found": True, "page": len(ids)}
    assert r["data"][0]["id"] == last and r["pagination"]["page"] == len(ids)
    # filtered out -> it says so rather than showing the wrong row
    other = client.get(f"/api/students?page_size=1&class_grade=12&focus={last}", headers=h).get_json()
    assert other["focus"]["found"] is False


def test_org_admin_raises_their_own_issues(client, world, principal):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    sa = User(full_name="SA", email="sa@x.com", role="SA")
    for u in (oa, sa):
        u.set_password("Password@123")
    db.session.add_all([oa, sa])
    db.session.commit()
    h = _as(client, "oa@x.com")
    r = client.post("/api/org-issues", headers=h, json={
        "reporting_date": date.today().isoformat(), "reporting_time": "10:30", "details": "Salaries delayed for two labs"})
    assert r.status_code == 201, r.get_json()
    issue = r.get_json()
    assert issue["workflow_status"] == "open" and issue["raised_by_name"] == "OA"
    assert client.patch(f"/api/org-issues/{issue['id']}", headers=h, json={"details": "x"}).status_code == 403  # locked
    # principals and trainers don't see them; the super admin reads them (and hears of them)
    assert client.get("/api/org-issues", headers=_as(client, "pr@x.com")).status_code == 403
    sa_h = _as(client, "sa@x.com")
    assert [x["id"] for x in client.get(f"/api/org-issues?organisation_id={world['org'].id}", headers=sa_h).get_json()["data"]] == [issue["id"]]
    assert client.post("/api/org-issues", headers=sa_h, json={"reporting_date": date.today().isoformat(),
                                                               "details": "y"}).status_code == 403
    box = client.get("/api/me/notifications?page_size=50", headers=sa_h).get_json()["data"]
    raised = [n for n in box if f"focus={issue['id']}" in n["link"]]
    assert len(raised) == 1 and raised[0]["title"].startswith("New issue from OA")      # one notice, not two
    assert f"_org={world['org'].id}" in raised[0]["link"] and "workflow_status=open" in raised[0]["link"]

    # the super admin resolves it, the way an org admin resolves a trainer's issue
    url = f"/api/workflow/org-issues/{issue['id']}/transition"
    done = {"workflow_status": "resolved", "resolution_note": "Released on the 5th"}
    assert client.post(url, headers=_as(client, "oa@x.com"), json=done).status_code == 403   # not their own
    sa_h = _as(client, "sa@x.com")
    assert client.post(url, headers=sa_h, json={"workflow_status": "resolved"}).status_code == 400   # says how
    assert client.post(url, headers=sa_h, json=done).status_code == 200
    assert client.post(url, headers=sa_h, json=done).status_code == 409                  # already resolved
    # ... the super admin's notice now says so; the org admin is told
    mine = [n for n in client.get("/api/me/notifications?page_size=50", headers=sa_h).get_json()["data"]
            if f"focus={issue['id']}" in n["link"]]
    assert mine[0]["title"].startswith("Resolved") and mine[0]["is_read"] and "workflow_status=resolved" in mine[0]["link"]
    told = client.get("/api/me/notifications?page_size=50", headers=_as(client, "oa@x.com")).get_json()["data"]
    assert any(n["title"] == "Your issue has been resolved" and f"focus={issue['id']}" in n["link"] for n in told)
    row = client.get("/api/org-issues", headers=_as(client, "oa@x.com")).get_json()["data"][0]
    assert row["workflow_status"] == "resolved" and row["resolution_note"] == "Released on the 5th"


def test_org_admin_adds_district_managers(client, world):
    kind, role = "district-managers", "DM"
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _as(client, "oa@x.com")
    district = str(world["school"].district_id)
    body = {"full_name": "Meera DM", "email": "meera.dm@x.com", "phone": "9876512345", "district_ids": [district]}
    assert client.post(f"/api/users/{kind}", headers=h, json={**body, "district_ids": []}).status_code == 400
    assert client.post(f"/api/users/{kind}", headers=h, json={**body, "phone": "123"}).status_code == 400
    r = client.post(f"/api/users/{kind}", headers=h, json=body)
    assert r.status_code == 201, r.get_json()
    login = r.get_json()["login"]
    assert login["username"] == "meera.dm@x.com" and login["name"] == "Meera DM"
    assert r.get_json()["user"]["districts"][0]["id"] == district
    listed = client.get(f"/api/users/{kind}?district_id={district}", headers=h).get_json()["data"]
    assert [u["email"] for u in listed] == ["meera.dm@x.com"]
    # (department logins aren't theirs: the super admin adds and lists those)
    assert client.get("/api/users/department-logins", headers=h).status_code == 403
    assert client.post("/api/users/department-logins", headers=h, json=body).status_code == 403
    # the org admin looks after their login too: listed in Users & Access, and can be disabled
    users = client.get("/api/users", headers=h).get_json()["data"]
    dm = next(u for u in users if u["email"] == "meera.dm@x.com")
    assert client.patch(f"/api/users/{dm['id']}", headers=h, json={"status": "disabled"}).status_code == 200
    # the login works (once enabled), as a district manager for that district
    client.patch(f"/api/users/{dm['id']}", headers=h, json={"status": "active"})
    signed = client.post("/api/auth/login", json={"email": "meera.dm@x.com", "password": login["password"]})
    assert signed.status_code == 200 and signed.get_json()["user"]["role"] == role


def test_super_admin_adds_department_logins(client, world):
    """Department logins are the super admin's: added for the organisation
    they pick (with its districts), listed, and their passwords reset from
    Users & Access. The org admin neither adds nor looks after them."""
    sa = User(full_name="SA", email="sa@x.com", role="SA")
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    for u in (sa, oa):
        u.set_password("Password@123")
    db.session.add_all([sa, oa])
    db.session.commit()
    org, district = str(world["org"].id), str(world["school"].district_id)
    body = {"full_name": "Asha Dept", "email": "asha.dept@x.com", "phone": "9876512345",
            "district_ids": [district], "organisation_id": org}
    h = _as(client, "sa@x.com")
    assert client.post("/api/users/department-logins", headers=h, json={**body, "organisation_id": None}).status_code == 400
    assert client.post("/api/users/department-logins", headers=h, json={**body, "district_ids": []}).status_code == 400
    r = client.post("/api/users/department-logins", headers=h, json=body)
    assert r.status_code == 201, r.get_json()
    login = r.get_json()["login"]
    assert r.get_json()["user"]["organisation_id"] == org
    listed = client.get(f"/api/users/department-logins?organisation_id={org}", headers=h).get_json()["data"]
    assert [u["email"] for u in listed] == ["asha.dept@x.com"]
    # the super admin resets their password (Users & Access) ...
    users = client.get("/api/users", headers=h).get_json()["data"]
    dept = next(u for u in users if u["email"] == "asha.dept@x.com")
    assert client.post(f"/api/users/{dept['id']}/reset-password", headers=h,
                       json={"new_password": "Fresh@2026x"}).status_code == 200
    # ... and the org admin doesn't see or touch them
    h = _as(client, "oa@x.com")
    assert all(u["email"] != "asha.dept@x.com" for u in client.get("/api/users", headers=h).get_json()["data"])
    assert client.post(f"/api/users/{dept['id']}/reset-password", headers=h,
                       json={"new_password": "Fresh@2026y"}).status_code == 403
    signed = client.post("/api/auth/login", json={"email": "asha.dept@x.com", "password": "Fresh@2026x"})
    assert signed.status_code == 200 and signed.get_json()["user"]["role"] == "DEPT"
    # ... and the super admin edits it: name, mobile, districts and email (the username)
    from app.models.geography import District
    other = District(organisation_id=world["org"].id, state_id=db.session.get(District, district).state_id, name="D2")
    db.session.add(other)
    db.session.commit()
    url = f"/api/users/department-logins/{dept['id']}"
    assert client.patch(url, headers=_as(client, "oa@x.com"), json={"full_name": "X"}).status_code == 403
    h = _as(client, "sa@x.com")
    assert client.patch(url, headers=h, json={"phone": "123"}).status_code == 400
    assert client.patch(url, headers=h, json={"email": "oa@x.com"}).status_code == 409
    r = client.patch(url, headers=h, json={"full_name": "Asha Rawat", "phone": "9123456780",
                                            "email": "asha.rawat@x.com", "district_ids": [str(other.id)]})
    assert r.status_code == 200, r.get_json()
    u = r.get_json()["user"]
    assert (u["full_name"], u["phone"], u["email"]) == ("Asha Rawat", "9123456780", "asha.rawat@x.com")
    assert [d["name"] for d in u["districts"]] == ["D2"]
    assert client.post("/api/auth/login", json={"email": "asha.rawat@x.com", "password": "Fresh@2026x"}).status_code == 200


def test_org_admin_sees_and_manages_only_their_schools_staff(client, world, principal, principal_record):
    org = world["org"]
    oa = User(organisation_id=org.id, full_name="OA", email="oa@x.com", role="OA")
    oa2 = User(organisation_id=org.id, full_name="OA Two", email="oa2@x.com", role="OA")
    for u in (oa, oa2):
        u.set_password("Password@123")
    db.session.add_all([oa, oa2])
    db.session.commit()
    h = _as(client, "oa@x.com")
    listed = client.get("/api/users", headers=h).get_json()
    assert sorted(u["role"] for u in listed["data"]) == ["PR", "VT"]      # no org admins, not even themselves
    assert listed["can_create"] == []
    # another org admin can't be touched; a trainer can only be disabled / enabled
    assert client.patch(f"/api/users/{oa2.id}", headers=h, json={"status": "disabled"}).status_code == 403
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    r = client.patch(f"/api/users/{vt.id}", headers=h, json={"status": "disabled", "full_name": "Renamed"})
    assert r.status_code == 200
    db.session.refresh(vt)
    assert (vt.status, vt.full_name) == ("disabled", "VT")
    # and they can see attendance but not verify it
    assert client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"}).status_code == 403  # disabled
    vt.status = "active"
    db.session.commit()
    _as(client, "vt@x.com")
    url, rid = _endorsable(client, world, "daily")
    r = client.post(f"/api/workflow/attendance/{rid}/endorse", headers=_as(client, "oa@x.com"), json={"decision": "endorsed"})
    assert r.status_code == 403


def test_a_principal_sees_only_their_schools_principals(client, world, principal, principal_record):
    from app.models.geography import Principal, School
    other_school = School(organisation_id=world["org"].id, name="Other School", udise_code="27000000009",
                          district_id=world["school"].district_id)
    db.session.add(other_school)
    db.session.flush()
    db.session.add(Principal(organisation_id=world["org"].id, full_name="Someone Else", linked_school_id=other_school.id))
    db.session.commit()
    names = [p["full_name"] for p in client.get("/api/principals", headers=_as(client, "pr@x.com")).get_json()["data"]]
    assert names == ["PR"]


def test_one_trainer_per_job_role_in_a_lab(client, world):
    # an org admin adding a second trainer on the same slot is refused
    org = world["org"]
    oa = User(organisation_id=org.id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _login(client, "oa@x.com")
    r = client.post("/api/trainers", headers=h, json=_trainer_body(world, full_name="Second VT", email="second.vt@x.com"))
    assert r.status_code == 400
    assert "already holds DDEO in this lab" in r.get_json()["message"]

    # the other slot is free
    ok = client.post("/api/trainers", headers=h, json=_trainer_body(
        world, full_name="Senior VT", email="senior.vt@x.com", job_role_ids=str(world["jr_high"].id)))
    assert ok.status_code == 201, ok.get_json()


def test_a_trainer_teaches_both_job_roles_with_the_orgs_initials_as_vtp(client, world):
    world["org"].name = "Rural Nurture and Advancement Foundation"
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    # the lab's 9-10 role already has the fixture's trainer: move them to another lab
    db.session.query(Trainer).update({"job_role_ids": None})
    db.session.commit()
    h = _login(client, "oa@x.com")
    low, high = str(world["jr_low"].id), str(world["jr_high"].id)
    both = _trainer_body(world, full_name="Both VT", email="both.vt@x.com", job_role_ids=[high, low, low],
                         vtp_name="Typed In Ltd.")
    r = client.post("/api/trainers", headers=h, json=both)
    assert r.status_code == 201, r.get_json()
    saved = client.get(f"/api/trainers/{r.get_json()['id']}", headers=h).get_json()
    assert saved["job_role_ids"] == f"{high},{low}"          # tidied: no repeats
    assert saved["vtp_name"] == "RNAF"                       # never what was typed
    # a second trainer can't take either of those roles
    again = client.post("/api/trainers", headers=h, json=_trainer_body(
        world, full_name="Other VT", email="other.vt@x.com", job_role_ids=high))
    assert again.status_code == 400 and "already holds JSD" in again.get_json()["message"]
    # ... and only the lab's own roles are offered
    stray = JobRole(organisation_id=world["org"].id, name="Stray", sector_id=world["lab"].sector_id, class_band="9-10")
    db.session.add(stray)
    db.session.commit()
    odd = client.post("/api/trainers", headers=h, json=_trainer_body(
        world, full_name="Odd VT", email="odd.vt@x.com", job_role_ids=str(stray.id)))
    assert odd.status_code == 400 and "this lab teaches" in odd.get_json()["message"]
    boot = client.get("/api/meta/bootstrap", headers=h).get_json()
    assert boot["organisation"]["initials"] == "RNAF"


def test_organisation_initials():
    assert Organisation(name="Sahyog Skills Foundation").initials == "SSF"
    assert Organisation(name="RNAF Demo Organisation").initials == "RNAFDO"
    assert Organisation(name="Society for Skills & Education of India").initials == "SSEI"


def test_a_lab_may_teach_one_class_band_only(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _login(client, "oa@x.com")
    lab = {"name": "Drone Lab", "school_id": str(world["school"].id), "sector_id": str(world["lab"].sector_id),
           "academic_year_of_setup": "2025-26"}
    only_high = client.post("/api/labs", headers=h, json={**lab, "job_role_11_12_id": str(world["jr_high"].id)})
    assert only_high.status_code == 201, only_high.get_json()
    none = client.post("/api/labs", headers=h, json=lab)
    assert none.status_code == 400 and "at least one job role" in none.get_json()["message"]


def test_admin_adds_a_trainer_with_their_profile(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _login(client, "oa@x.com")
    base = _trainer_body(world, full_name="New VT", job_role_ids=str(world["jr_high"].id), phone="9876543210",
                         email="new.vt@x.com")
    general = {"father_name": "Ramesh", "dob": "1990-04-01", "gender": "Male", "aadhaar_number": "123412341234"}
    # a started section must be complete, and formats are checked
    r = client.post("/api/trainers", headers=h, json={**base, **general, "bank_name": "SBI"})
    assert r.status_code == 400 and "Please fill in" in r.get_json()["message"]
    r = client.post("/api/trainers", headers=h, json={**base, **general, "beneficiary_name": "New VT", "bank_name": "SBI",
                                                      "account_number": "123456789012", "ifsc_code": "BAD"})
    assert r.status_code == 400 and "IFSC" in r.get_json()["message"]
    r = client.post("/api/trainers", headers=h, json={
        **base, **general,
        "qualifications": [{"qualification": "Graduation", "course": "BCA", "institution": "Pune University",
                            "passing_year": 2012}, {"course": ""}],
    })
    assert r.status_code == 201, r.get_json()
    assert "aadhaar_number" not in r.get_json() and "father_name" not in r.get_json()   # never in the list row
    tid = r.get_json()["id"]
    # their login came with it: the email is the username, the password is shown this once
    login = r.get_json()["login"]
    assert login["username"] == "new.vt@x.com"
    signed_in = client.post("/api/auth/login", json={"email": login["username"], "password": login["password"]})
    assert signed_in.status_code == 200 and signed_in.get_json()["user"]["must_change_password"] is True
    assert "login" not in client.get(f"/api/trainers/{tid}", headers=h).get_json()
    # the same email can't make a second login
    again = client.post("/api/trainers", headers=h, json={**base, "trainer_status": "exited"})
    assert again.status_code == 400 and "already exists" in again.get_json()["message"]
    full = client.get(f"/api/trainers/{tid}", headers=h).get_json()
    assert full["father_name"] == "Ramesh" and full["aadhaar_number"] == "XXXXXXXX1234"
    assert [q["course"] for q in full["qualifications"]] == ["BCA"]            # the blank row is skipped
    # sending the masked number back keeps the real one
    assert client.patch(f"/api/trainers/{tid}", headers=h, json={"aadhaar_number": "XXXXXXXX1234"}).status_code == 200
    from app.models.lab import Trainer as T
    assert db.session.get(T, tid).aadhaar_number == "123412341234"


def test_lab_slot_rejects_a_job_role_from_the_wrong_band(client, world):
    org = world["org"]
    oa = User(organisation_id=org.id, full_name="OA2", email="oa2@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _login(client, "oa2@x.com")
    r = client.post("/api/labs", headers=h, json={
        "name": "Bad Lab", "school_id": str(world["school"].id), "sector_id": str(world["lab"].sector_id),
        "job_role_9_10_id": str(world["jr_high"].id), "job_role_11_12_id": str(world["jr_high"].id),
        "academic_year_of_setup": "2024-25",
    })
    assert r.status_code == 400
    assert "cannot fill the 9-10 slot" in r.get_json()["message"]


# ------------------------------------------------------------- lab equipment
def _other_trainer(world):
    t = Trainer(organisation_id=world["org"].id, full_name="Someone Else",
                school_id=world["school"].id, lab_id=world["lab"].id)
    db.session.add(t)
    db.session.commit()
    return t


def _equipment(world, **extra):
    return {"lab_id": str(world["lab"].id), "name": "Desktop computer",
            "receipt_date": date.today().isoformat(), **extra}


def test_trainer_owns_the_equipment_they_add(client, world):
    other = _other_trainer(world)
    h = _login(client)
    # even if another trainer is sent, a trainer's equipment is their own
    r = client.post("/api/equipment", headers=h, json=_equipment(world, trainer_id=str(other.id)))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["trainer_name"] == "VT"
    assert body["school_id"] == str(world["school"].id)  # follows the lab
    assert body["lab_name"] == world["lab"].name


def test_trainer_cannot_edit_a_saved_record(client, world):
    h = _login(client)
    eq = client.post("/api/equipment", headers=h, json=_equipment(world)).get_json()
    r = client.patch(f"/api/equipment/{eq['id']}", headers=h, json={"note": "Kept in cupboard 2"})
    assert r.status_code == 403
    assert "can't be edited" in r.get_json()["message"]
    boot = client.get("/api/meta/bootstrap", headers=h).get_json()
    assert boot["resources"]["equipment"]["can_edit"] is False


def test_equipment_needs_a_name_and_a_past_date(client, world):
    h = _login(client)
    assert client.post("/api/equipment", headers=h, json=_equipment(world, name="  ")).status_code == 400
    future = (date.today() + timedelta(days=5)).isoformat()
    r = client.post("/api/equipment", headers=h, json=_equipment(world, receipt_date=future))
    assert r.status_code == 400
    assert "future" in r.get_json()["message"]


def test_maintenance_log_entry(client, world):
    h = _login(client)
    eq = client.post("/api/equipment", headers=h, json=_equipment(world)).get_json()
    entry = {"equipment_id": eq["id"], "date": date.today().isoformat(),
             "issue": "Screen flickers", "maintenance_status": "Reported", "note": "Reported to vendor"}
    r = client.post("/api/equipment-maintenance", headers=h, json=entry)
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["equipment_name"] == "Desktop computer"

    # the trainer reports it - always "Reported"; they can't set any other status
    for asked in ("Resolved", "Under Progress", "lost"):
        r = client.post("/api/equipment-maintenance", headers=h, json={**entry, "maintenance_status": asked})
        assert r.status_code == 201 and r.get_json()["maintenance_status"] == "Reported"
    # ... nor move it on: that's the admin's (Resolve)
    r = client.post(f"/api/workflow/equipment-maintenance/{r.get_json()['id']}/status", headers=h,
                    json={"maintenance_status": "Resolved", "resolution": "Fixed it myself"})
    assert r.status_code == 403
    future = (date.today() + timedelta(days=5)).isoformat()
    assert client.post("/api/equipment-maintenance", headers=h, json={**entry, "date": future}).status_code == 400


# -------------------------------------------------------- location (sealed)
PUNE = {"lat": 18.5204, "lng": 73.8567, "accuracy": 12.5, "captured_at": "2026-09-25T09:30:00Z"}


def _sealed(client, h, **where):
    """A fix as the browser gets it: detected, then sealed by the server."""
    r = client.post("/api/location/seal", headers=h, json={**PUNE, **where})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _save(client, url, body, fix="seal", **where):
    """Post a form the way a trainer's browser does, with the sealed fix."""
    h = _login(client)
    if fix == "seal":
        fix = _sealed(client, h, **where)
    return client.post(url, headers=h, json={**body, **({"location_fix": fix} if fix else {})})


def test_seal_refuses_nonsense(client, world):
    h = _login(client)
    for bad in ({"lat": 95}, {"lng": "east"}, {"accuracy": -3}):
        r = client.post("/api/location/seal", headers=h, json={**PUNE, **bad})
        assert r.status_code == 400, bad


# ------------------------------------------------------------ guest lectures
def _lecture(world, **extra):
    return {"lab_id": str(world["lab"].id), "job_role_id": str(world["jr_low"].id),
            "class_grade": "9", "sections": "A,B", "reporting_date": date.today().isoformat(),
            "lecturer_name": "Dr. Meera Rao", "lecturer_qualification": "M.Tech",
            "lecturer_email": "meera@example.com", "lecturer_phone": "9800000000",
            "lecturer_experience": "8 years", "topic": "Networking basics",
            **{f: f"uploads/x/lecture-{i}.jpg" for i, f in enumerate(LECTURE_PHOTOS, 1)}, **extra}


LECTURE_PHOTOS = ("photo_url", "photo_2_url", "photo_3_url", "photo_4_url")
VISIT_PHOTOS = ("picture_url", "picture_2_url", "picture_3_url", "picture_4_url")


@pytest.mark.parametrize("url, body, photos", [("/api/guest-lectures", "_lecture", LECTURE_PHOTOS),
                                               ("/api/field-visits", "_visit", VISIT_PHOTOS)])
def test_visits_and_lectures_need_four_photos_and_a_readable_report(client, world, url, body, photos):
    make = globals()[body]
    # every one of the four photos is needed
    r = _save(client, url, make(world, **{photos[2]: None}))
    assert r.status_code == 400 and "photo 3" in r.get_json()["message"]
    # the report is optional - but a PDF, a Word file or a photo when there is
    # one (change request, 24 Dec 2026: not only a PDF)
    for bad in ("uploads/x/report.xlsx", "uploads/x/report.zip"):
        r = _save(client, url, make(world, report_url=bad))
        assert r.status_code == 400 and "PDF, a Word file or a photo" in r.get_json()["message"], bad
    r = _save(client, url, make(world, report_url="uploads/x/report.docx"))
    assert r.status_code == 201, r.get_json()
    r = _save(client, url, make(world, report_url="uploads/x/Visit Report.pdf"))
    assert r.status_code == 201, r.get_json()
    saved = r.get_json()
    assert all(saved[f] for f in photos) and saved["report_url"].endswith(".pdf")


@pytest.mark.parametrize("url, body, photos", [("/api/guest-lectures", "_lecture", LECTURE_PHOTOS),
                                               ("/api/field-visits", "_visit", VISIT_PHOTOS)])
def test_visits_and_lectures_open_in_full_for_whoever_lists_them(client, world, url, body, photos):
    """The View window: the trainer and an org admin open the same record - its
    school, who filled it in, when, and a link for each photo."""
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    saved = _save(client, url, globals()[body](world))
    assert saved.status_code == 201, saved.get_json()
    for email in ("vt@x.com", "oa@x.com"):
        r = client.get(f"{url}/{saved.get_json()['id']}", headers=_as(client, email))
        assert r.status_code == 200, (email, r.get_json())
        rec = r.get_json()
        assert (rec["school_name"], rec["filled_by_name"]) == ("Sch", "VT"), email
        assert rec["location_captured_at"].startswith("2026-09-25T09:30")
        assert all(f.replace("_url", "_src") in rec for f in photos)


def test_guest_lecture_with_only_the_simple_fields(client, world):
    r = _save(client, "/api/guest-lectures", _lecture(world))
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["school_id"] == str(world["school"].id)  # follows the lab


@pytest.mark.parametrize("change, message", [
    ({"lecturer_name": ""}, "lecturer's name"),
    ({"topic": " "}, "topic"),
    ({"class_grade": None}, "class"),
])
def test_guest_lecture_required_answers(client, world, change, message):
    r = _save(client, "/api/guest-lectures", _lecture(world, **change))
    assert r.status_code == 400
    assert message in r.get_json()["message"]


def test_guest_lecture_cannot_be_dated_in_the_future(client, world):
    future = (date.today() + timedelta(days=5)).isoformat()
    r = _save(client, "/api/guest-lectures", _lecture(world, reporting_date=future))
    assert r.status_code == 400


def test_guest_lecture_records_where_it_was_logged(client, world):
    from sqlalchemy import text
    r = _save(client, "/api/guest-lectures", _lecture(world))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert (body["location_lat"], body["location_lng"]) == (18.5204, 73.8567)
    assert body["location_accuracy_m"] == 12.5
    assert body["location_captured_at"].startswith("2026-09-25T09:30")
    # it is a real geographic point: PostGIS measures from it in metres
    metres = db.session.execute(text(
        "SELECT ST_Distance(location, ST_MakePoint(73.8567, 18.5304)::geography) "
        "FROM guest_lecture WHERE id = :id"), {"id": body["id"]}).scalar()
    assert 1100 < metres < 1120  # 0.01 degree of latitude is ~1.1 km


def test_trainer_must_share_location(client, world):
    r = _save(client, "/api/guest-lectures", _lecture(world), fix=None)
    assert r.status_code == 400
    assert "Detect My Location" in r.get_json()["message"]


@pytest.mark.parametrize("edit", [
    {"lat": 19.0760},                            # moved to Mumbai in dev tools
    {"accuracy": 3.0},                           # made to look more precise
    {"issued_at": "2099-01-01T00:00:00+00:00"},  # kept "fresh" forever
    {"sig": "0" * 64},
])
def test_an_edited_location_is_refused(client, world, edit):
    h = _login(client)
    fix = {**_sealed(client, h), **edit}
    r = client.post("/api/guest-lectures", headers=h, json={**_lecture(world), "location_fix": fix})
    assert r.status_code == 400
    assert "couldn't be verified" in r.get_json()["message"]


def test_someone_elses_location_is_refused(client, world, app):
    from app.services.location_seal import seal
    other = User(organisation_id=world["org"].id, full_name="Other", email="other@x.com", role="VT")
    other.set_password("Password@123")
    db.session.add(other)
    db.session.commit()
    with app.test_request_context():
        fix = seal(other.id, 18.5204, 73.8567, 12.5)
    r = _save(client, "/api/guest-lectures", _lecture(world), fix=fix)
    assert r.status_code == 400


def test_a_stale_location_is_refused(client, world, app, monkeypatch):
    from datetime import datetime, timezone
    from app.services import location_seal
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    long_ago = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(location_seal, "_now", lambda: long_ago)
    with app.test_request_context():
        fix = location_seal.seal(vt.id, 18.5204, 73.8567, 12.5)
    monkeypatch.undo()
    r = _save(client, "/api/guest-lectures", _lecture(world), fix=fix)
    assert r.status_code == 400
    assert "out of date" in r.get_json()["message"]


# -------------------------------------------------------------- field visits
def _visit(world, **extra):
    return {"lab_id": str(world["lab"].id), "job_role_id": str(world["jr_low"].id),
            "class_grade": "9", "sections": "A", "reporting_date": date.today().isoformat(),
            "organisation_name": "Tata Motors", "address": "Pimpri, Pune",
            "activities": "Assembly line walkthrough", "purpose": "See industrial automation",
            "contact_person": "R. Kulkarni", "contact_designation": "HR Manager",
            "contact_email": "hr@example.com", "contact_mobile": "9811111111",
            **{f: f"uploads/x/visit-{i}.jpg" for i, f in enumerate(VISIT_PHOTOS, 1)}, **extra}


def test_field_visit_with_only_the_simple_fields(client, world):
    r = _save(client, "/api/field-visits", _visit(world), lat=18.6298, lng=73.7997, accuracy=20)
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["school_id"] == str(world["school"].id)  # follows the lab
    assert (body["location_lat"], body["location_lng"]) == (18.6298, 73.7997)


@pytest.mark.parametrize("change, message", [
    ({"organisation_name": "", "address": ""}, "organisation"),
    ({"job_role_id": None}, "job role"),
    ({"class_grade": None}, "class"),
])
def test_field_visit_required_answers(client, world, change, message):
    r = _save(client, "/api/field-visits", _visit(world, **change))
    assert r.status_code == 400
    assert message in r.get_json()["message"]


def test_field_visit_needs_a_location(client, world):
    r = _save(client, "/api/field-visits", _visit(world), fix=None)
    assert r.status_code == 400
    assert "Detect My Location" in r.get_json()["message"]


def test_field_visit_class_must_match_the_job_role(client, world):
    ok = _save(client, "/api/field-visits", _visit(world, job_role_id=str(world["jr_high"].id), class_grade="11"))
    assert ok.status_code == 201, ok.get_json()
    bad = _save(client, "/api/field-visits", _visit(world, class_grade="11"))
    assert bad.status_code == 400
    assert "not taught under this job role" in bad.get_json()["message"]


# ------------------------------------------------- who attended (Attend button)
@pytest.mark.parametrize("url, body", [("/api/guest-lectures", _lecture), ("/api/field-visits", _visit)])
def test_attendance_is_saved_and_read_back(client, world, url, body):
    a, b, c = (str(s.id) for s in world["students"])
    marks = [{"student_id": a, "present": True}, {"student_id": b, "present": False},
             {"student_id": c, "present": True}]
    r = _save(client, url, body(world, sections="A,B", student_marks=marks))
    assert r.status_code == 201, r.get_json()
    got = client.get(f"{url}/{r.get_json()['id']}", headers=_login(client)).get_json()
    attended = {m["student_id"] for m in got["student_marks"] if m["present"]}
    assert attended == {a, c}


@pytest.mark.parametrize("url, body", [("/api/guest-lectures", _lecture), ("/api/field-visits", _visit)])
def test_attendance_cannot_name_someone_elses_student(client, world, url, body):
    # same school, but not in this trainer's lab
    stranger = Student(organisation_id=world["org"].id, school_id=world["school"].id,
                       first_name="Not", last_name="Yours", class_grade="9")
    db.session.add(stranger)
    db.session.commit()
    marks = [{"student_id": str(stranger.id), "present": True}]
    r = _save(client, url, body(world, student_marks=marks))
    assert r.status_code == 400
    assert "outside your classes" in r.get_json()["message"]


# -------------------------------------------------------------------- issues
def _issue(world, **extra):
    return {"lab_id": str(world["lab"].id), "reporting_date": date.today().isoformat(),
            "reporting_time": "10:45", "details": "Two computers won't start", **extra}


def test_issue_with_date_time_location_and_text(client, world, app):
    r = _save(client, "/api/issues", _issue(world))
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["reporting_time"] == "10:45:00"
    assert (body["location_lat"], body["location_lng"]) == (18.5204, 73.8567)
    assert body["workflow_status"] == "open"
    # filed as the trainer themselves
    tr = db.session.query(Trainer).filter_by(full_name="VT").one()
    assert body["trainer_id"] == str(tr.id)


@pytest.mark.parametrize("change, message", [
    ({"details": "  "}, "Describe the issue"),
    ({"reporting_date": (date.today() + timedelta(days=5)).isoformat()}, "future"),
])
def test_issue_required_answers(client, world, change, message):
    r = _save(client, "/api/issues", _issue(world, **change))
    assert r.status_code == 400
    assert message in r.get_json()["message"]


def test_issue_needs_a_location(client, world):
    r = _save(client, "/api/issues", _issue(world), fix=None)
    assert r.status_code == 400
    assert "Detect My Location" in r.get_json()["message"]


# ------------------------------------------- academic year + yearly targets
@pytest.mark.parametrize("on, year", [
    ("2024-08-01", "Custom 2024"),   # inside a year the organisation set up
    ("2025-09-10", "2025-26"),       # none set up: June-May school year
    ("2026-02-10", "2025-26"),
    ("2026-06-01", "2026-27"),
])
def test_year_follows_the_date(client, world, on, year, monkeypatch):
    # (these dates are in years that have ended - open them for this test)
    monkeypatch.setattr("app.services.academic_year.current_year_label", lambda *a, **k: "2000-01")
    db.session.add(AcademicYear(organisation_id=world["org"].id, label="Custom 2024",
                                start_date=date(2024, 1, 1), end_date=date(2024, 12, 31)))
    db.session.commit()
    # even a client that sends the "current" year gets the date's own year
    r = _save(client, "/api/guest-lectures", _lecture(world, reporting_date=on, academic_year="2025-26"))
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["academic_year"] == year


def test_field_visit_targets_per_level(client, world, monkeypatch):
    # (2025-26 has ended - open it for this test)
    monkeypatch.setattr("app.services.academic_year.current_year_label", lambda *a, **k: "2000-01")
    for cls, when in (("9", "2025-08-01"), ("9", "2025-11-12"), ("10", "2025-12-01")):
        r = _save(client, "/api/field-visits", _visit(world, class_grade=cls, reporting_date=when))
        assert r.status_code == 201, r.get_json()
    h = _login(client)

    body = client.get("/api/targets/field-visits?academic_year=2025-26", headers=h).get_json()
    assert body["target"] == 2
    by_class = {row["class_grade"]: row for row in body["rows"]}
    assert set(by_class) == {"9", "10", "11", "12"}   # the lab runs both slots
    assert (by_class["9"]["count"], by_class["9"]["met"], by_class["9"]["level"]) == (2, True, 1)
    assert (by_class["10"]["count"], by_class["10"]["remaining"]) == (1, 1)
    assert by_class["11"]["count"] == 0

    met = client.get("/api/targets/field-visits?academic_year=2025-26&status=met", headers=h).get_json()
    assert [row["class_grade"] for row in met["rows"]] == ["9"]
    not_met = client.get("/api/targets/field-visits?academic_year=2025-26&status=not_met", headers=h).get_json()
    assert sorted(row["class_grade"] for row in not_met["rows"]) == ["10", "11", "12"]
    # another year starts from nothing
    other = client.get("/api/targets/field-visits?academic_year=2024-25", headers=h).get_json()
    assert all(row["count"] == 0 for row in other["rows"])


def test_guest_lecture_target_is_fifteen(client, world):
    body = client.get("/api/targets/guest-lectures", headers=_login(client)).get_json()
    assert body["target"] == 15
    assert body["academic_year"] == body["current_year"]
    assert "2025-26" in body["years"]


# ------------------------------------------------------ promotion + status
def _class_of(world, year="2024-25", grade="9", verified=(True, True, True)):
    for s, v in zip(world["students"], verified):
        s.academic_year, s.class_grade = year, grade
        s.verification_status = "verified" if v else "pending"
    db.session.commit()
    return [str(s.id) for s in world["students"]]


def test_moving_up_into_class_11_needs_verifying_again(client, world):
    a, b, c = _class_of(world, grade="10")
    r = client.post("/api/promotion", headers=_login(client), json={
        "from_year": "2024-25", "class_grade": "10", "promote": [a, b], "hold_back": [c]})
    assert r.status_code == 200, r.get_json()
    moved, held = db.session.get(Student, a), db.session.get(Student, c)
    assert (moved.class_grade, moved.verification_status) == ("11", "pending")   # verified again at Class 11
    assert held.verification_status == "verified"                                # still in Class 10


def test_previous_students_join_class_11(client, world):
    from app.services.academic_year import academic_year_for
    this_year = academic_year_for(world["org"].id, date.today())
    a, b, c = world["students"]
    for s, (status, year) in zip((a, b, c), (("Completed", "2024-25"), ("Studying", "2023-24"), ("Studying", this_year))):
        s.class_grade, s.enrolment_status, s.academic_year, s.verification_status = "10", status, year, "verified"
    db.session.commit()
    h = _login(client)
    listed = client.get(f"/api/students/previous?lab_id={world['lab'].id}", headers=h).get_json()["data"]
    assert sorted(x["id"] for x in listed) == sorted([str(a.id), str(b.id)])   # not the one in Class 10 now
    r = client.post("/api/students/previous", headers=h, json={
        "lab_id": str(world["lab"].id), "section": "A", "student_ids": [str(a.id), str(b.id)]})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["added"] == 2 and all(x["roll_number"].startswith("11A-") for x in r.get_json()["students"])
    s = db.session.get(Student, a.id)
    assert (s.class_grade, s.enrolment_status, s.verification_status, s.academic_year) == ("11", "Studying", "pending", this_year)
    # their Class 10 year is kept in the history
    hist = client.get(f"/api/promotion/history/{a.id}", headers=h).get_json()
    assert "Joined Class 11" in str(hist)
    # someone still in Class 10 this year can't be pulled in this way
    bad = client.post("/api/students/previous", headers=h, json={
        "lab_id": str(world["lab"].id), "section": "A", "student_ids": [str(c.id)]})
    assert bad.status_code == 400


def test_only_an_admin_verifies_a_student(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    sid = str(world["students"][0].id)
    url = f"/api/workflow/students/{sid}/verify"
    # the trainer adds students but doesn't verify them - neither directly nor by editing
    assert client.post(url, headers=_as(client, "vt@x.com"), json={"verification_status": "verified"}).status_code == 403
    client.patch(f"/api/students/{sid}", headers=_as(client, "vt@x.com"), json={"verification_status": "verified"})
    assert db.session.get(Student, sid).verification_status == "pending"
    r = client.post(url, headers=_as(client, "oa@x.com"), json={"verification_status": "verified"})
    assert r.status_code == 200, r.get_json()
    assert db.session.get(Student, sid).verification_status == "verified"


def test_promotion_preview(client, world):
    a, b, c = _class_of(world, verified=(True, True, False))
    body = client.get("/api/promotion/preview?from_year=2024-25&class_grade=9", headers=_login(client)).get_json()
    assert body["ended"] and body["to_year"] == "2025-26"
    rows = {r["id"]: r for r in body["students"]}
    assert rows[a]["to_class"] == "10" and rows[a]["eligible"]
    assert not rows[c]["eligible"] and "Verify" in rows[c]["reason"]


def test_promote_and_hold_back(client, world):
    from app.models.student import StudentPromotion
    a, b, c = _class_of(world)
    r = client.post("/api/promotion", headers=_login(client), json={
        "from_year": "2024-25", "class_grade": "9", "promote": [a, b], "hold_back": [c]})
    assert r.status_code == 200, r.get_json()
    assert (r.get_json()["promoted"], r.get_json()["held_back"]) == (2, 1)
    s_a, s_c = (db.session.get(Student, x) for x in (a, c))
    assert (s_a.class_grade, s_a.academic_year) == ("10", "2025-26")
    assert (s_c.class_grade, s_c.academic_year) == ("9", "2025-26")      # repeats Class 9
    outcomes = {str(p.student_id): p.outcome for p in db.session.query(StudentPromotion)}
    assert outcomes == {a: "Promoted", b: "Promoted", c: "Held Back"}
    # the same class can't be promoted twice
    again = client.post("/api/promotion", headers=_login(client), json={
        "from_year": "2024-25", "class_grade": "9", "promote": [a]})
    assert again.status_code == 400


def test_class_12_completes_the_course(client, world):
    a, b, c = _class_of(world, grade="12")
    r = client.post("/api/promotion", headers=_login(client), json={
        "from_year": "2024-25", "class_grade": "12", "promote": [a]})
    assert r.get_json()["completed"] == 1
    s = db.session.get(Student, a)
    assert (s.enrolment_status, s.class_grade) == ("Completed", "12")
    # a finished student drops out of class rosters
    roster = client.get("/api/students?enrolment_status=Studying&class_grade=12", headers=_login(client)).get_json()
    assert a not in {row["id"] for row in roster["data"]}


def test_promotion_waits_for_the_year_to_end(client, world):
    a, b, c = _class_of(world, year="2026-27")
    r = client.post("/api/promotion", headers=_login(client), json={
        "from_year": "2026-27", "class_grade": "9", "promote": [a]})
    assert r.status_code == 400
    assert "once 2026-27 has ended" in r.get_json()["message"]


def test_unverified_students_are_not_promoted(client, world):
    a, b, c = _class_of(world, verified=(True, True, False))
    r = client.post("/api/promotion", headers=_login(client), json={
        "from_year": "2024-25", "class_grade": "9", "promote": [a, c]})
    assert r.status_code == 400
    assert "Verify these students first" in r.get_json()["message"]


def _this_year(world):
    from app.services.academic_year import academic_year_for
    return academic_year_for(world["org"].id, date.today())


def test_trainer_cannot_change_class_by_editing(client, world):
    a, b, c = _class_of(world, year=_this_year(world))
    r = client.patch(f"/api/students/{a}", headers=_login(client), json={"class_grade": "10"})
    assert r.status_code == 400
    assert "Promote Students" in r.get_json()["message"]


def test_a_closed_academic_year_cannot_be_changed(client, world, principal):
    """Records of a year that has ended are read-only for trainers,
    principals and org admins - only the super admin may correct them."""
    a, b, c = _class_of(world)                     # 2024-25: over
    h = _as(client, "vt@x.com")
    r = client.patch(f"/api/students/{a}", headers=h, json={"father_name": "Someone"})
    assert r.status_code == 403 and "previous academic year (2024-25)" in r.get_json()["message"]
    assert client.post(f"/api/promotion/students/{a}/status", headers=h,
                       json={"enrolment_status": "Dropped Out", "reason": "x"}).status_code == 403
    row = next(x for x in client.get("/api/students", headers=h).get_json()["data"] if x["id"] == a)
    assert row["past_year"] is True
    # nothing new dated in a closed year, either
    _school_located(world)
    r = _save(client, "/api/guest-lectures", _lecture(world, reporting_date="2025-01-10"))
    assert r.status_code == 400 and "previous academic year" in r.get_json()["message"]
    # promotion still moves them on - that's how a year closes
    r = client.post("/api/promotion", headers=_as(client, "vt@x.com"), json={
        "from_year": "2024-25", "class_grade": "9", "promote": [a, b, c]})
    assert r.status_code == 200, r.get_json()
    # the rule itself: closed for everyone but the super admin
    from werkzeug.exceptions import Forbidden
    from app.services.academic_year import guard_closed_year
    old = db.session.get(Student, b)
    old.academic_year = "2024-25"
    guard_closed_year(old, User(role="SA"))               # no objection
    for role in ("OA", "PR", "VT"):
        with pytest.raises(Forbidden):
            guard_closed_year(old, User(role=role))
    db.session.rollback()


def test_a_student_leaves_in_three_steps(client, world, principal, principal_record):
    """Trainer marks as leaving -> principal records the TC -> org admin confirms."""
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    a, b, c = _class_of(world, year=_this_year(world))
    url = f"/api/promotion/students/{a}/status"
    h = _as(client, "vt@x.com")
    assert client.post(url, headers=h, json={"enrolment_status": "Dropped Out"}).status_code == 400  # needs a reason
    # 1. the trainer marks them as leaving - they're still on the list until it's confirmed
    r = client.post(url, headers=h, json={"enrolment_status": "Dropped Out", "reason": "Family moved"})
    assert r.status_code == 200, r.get_json()
    s = db.session.get(Student, a)
    assert (s.enrolment_status, s.leaving_stage, s.leaving_type) == ("Studying", "requested", "Dropped Out")
    assert client.post(url, headers=h, json={"enrolment_status": "Dropped Out", "reason": "x"}).status_code == 400
    assert client.post(url, headers=h, json={"enrolment_status": "Studying"}).status_code == 400    # no rejoining
    box = _mine(client, "pr@x.com")
    assert box["unread"] == 1 and "TC needed" in box["data"][0]["title"]
    # the org admin can't skip the principal's TC
    assert client.post(f"/api/promotion/students/{a}/left", headers=_as(client, "oa@x.com")).status_code == 400
    # 2. the principal records the TC (a photo is required)
    tc = f"/api/promotion/students/{a}/tc"
    assert client.post(tc, headers=_as(client, "vt@x.com"), json={"tc_url": "uploads/tc.jpg"}).status_code == 403
    assert client.post(tc, headers=_as(client, "pr@x.com"), json={"tc_number": "TC/1"}).status_code == 400
    r = client.post(tc, headers=_as(client, "pr@x.com"), json={"tc_url": "uploads/tc.jpg", "tc_number": "TC/1"})
    assert r.status_code == 200, r.get_json()
    assert any("TC to verify" in n["title"] for n in _mine(client, "oa@x.com")["data"])
    # 3. the org admin checks it and confirms - now they've left, for good
    r = client.post(f"/api/promotion/students/{a}/left", headers=_as(client, "oa@x.com"))
    assert r.status_code == 200, r.get_json()
    s = db.session.get(Student, a)
    assert (s.enrolment_status, s.leaving_stage, s.tc_number) == ("Dropped Out", "left", "TC/1")
    # every step is in their history
    hist = client.get(f"/api/promotion/history/{a}", headers=_as(client, "oa@x.com")).get_json()
    assert [y["outcome"] for y in hist["years"]][:3] == ["Dropped Out", "TC issued", "Marked as leaving"]
    assert hist["current"]["tc_number"] == "TC/1" and hist["current"]["tc_verified_on"]   # the TC, in their history
    row = client.get(f"/api/students/{a}", headers=_as(client, "oa@x.com")).get_json()
    assert row["status_label"] == "Left"


def test_a_leaving_student_is_not_promoted(client, world):
    a, b, c = _class_of(world)
    s = db.session.get(Student, a)                # marked as leaving before the year ended
    s.leaving_stage, s.leaving_type = "requested", "Transferred Out"
    db.session.commit()
    rows = {r["id"]: r for r in client.get("/api/promotion/preview?from_year=2024-25&class_grade=9",
                                          headers=_login(client)).get_json()["students"]}
    assert not rows[a]["eligible"] and rows[a]["reason"] == "Leaving the school"


# --------------------------------------------------------------- redis cache
@pytest.fixture
def cache_on(app):
    """The real Redis cache, under a prefix of its own."""
    import uuid
    app.config.update(CACHE_ENABLED=True, CACHE_PREFIX=f"rnaf-test-{uuid.uuid4().hex[:8]}")
    yield
    app.config["CACHE_ENABLED"] = False


def test_reads_are_cached_until_something_changes(client, world, cache_on):
    h = _login(client)
    first = client.get("/api/equipment", headers=h)
    assert first.headers["X-Cache"] == "MISS"
    again = client.get("/api/equipment", headers=h)
    assert again.headers["X-Cache"] == "HIT"
    assert again.get_json() == first.get_json()

    # a write in the organisation makes the next read fresh - and complete
    made = client.post("/api/equipment", headers=h, json={
        "lab_id": str(world["lab"].id), "name": "Projector", "receipt_date": date.today().isoformat()})
    assert made.status_code == 201
    after = client.get("/api/equipment", headers=h)
    assert after.headers["X-Cache"] == "MISS"
    assert [r["name"] for r in after.get_json()["data"]] == ["Projector"]


def test_bootstrap_and_dashboards_are_cached(client, world, cache_on):
    h = _login(client)
    for url in ("/api/meta/bootstrap", "/api/dashboard/summary", "/api/targets/guest-lectures"):
        assert client.get(url, headers=h).headers["X-Cache"] == "MISS", url
        assert client.get(url, headers=h).headers["X-Cache"] == "HIT", url


def test_app_works_when_redis_is_down(client, world, cache_on, app):
    app.config["CACHE_REDIS_URL"] = "redis://localhost:1/0"   # nothing listens there
    try:
        r = client.get("/api/equipment", headers=_login(client))
        assert r.status_code == 200
        assert "X-Cache" not in r.headers
    finally:
        app.config.pop("CACHE_REDIS_URL")


# -------------------------------------------------- filtering by one section
def test_section_filter_on_multi_section_records(client, world):
    for sections, topic in (("A,B", "Both"), ("B", "Only B"), ("A", "Only A")):
        r = _save(client, "/api/guest-lectures", _lecture(world, sections=sections, topic=topic))
        assert r.status_code == 201, r.get_json()
    h = _login(client)
    topics = lambda q: sorted(x["topic"] for x in client.get(f"/api/guest-lectures?{q}", headers=h).get_json()["data"])
    assert topics("section=B") == ["Both", "Only B"]
    assert topics("section=A") == ["Both", "Only A"]
    assert topics("section=A,B") == ["Both", "Only A", "Only B"]
    assert topics("section=C") == []


# ---------------------------------------------------------------- my profile
GENERAL = {"full_name": "VT", "father_name": "Ramesh Kumar", "dob": "1990-05-14", "gender": "Female",
           "phone": "9876543210", "email": "vt@example.com", "aadhaar_number": "123412341234"}


def test_profile_general_section_must_be_complete(client, world):
    h = _login(client)
    r = client.patch("/api/profile", headers=h, json={"father_name": "Ramesh Kumar"})
    assert r.status_code == 400
    assert "Please fill in" in r.get_json()["message"] and "Aadhaar" in r.get_json()["message"]
    ok = client.patch("/api/profile", headers=h, json=GENERAL)
    assert ok.status_code == 200, ok.get_json()
    body = ok.get_json()
    assert body["aadhaar_number"] == "XXXXXXXX1234"            # never sent back whole
    assert {"father_name", "dob", "gender", "aadhaar_number"} <= set(body["locked"])


def test_locked_details_cannot_be_changed_but_others_can(client, world):
    h = _login(client)
    assert client.patch("/api/profile", headers=h, json=GENERAL).status_code == 200
    r = client.patch("/api/profile", headers=h, json={**GENERAL, "dob": "1991-01-01"})
    assert r.status_code == 400 and "can't be changed" in r.get_json()["message"]
    # re-saving the section as the page shows it (Aadhaar masked) is fine
    same = {**GENERAL, "aadhaar_number": "XXXXXXXX1234", "phone": "9123456789", "blood_group": "O+"}
    r = client.patch("/api/profile", headers=h, json=same)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["phone"] == "9123456789"


@pytest.mark.parametrize("field, value", [
    ("aadhaar_number", "1234"), ("phone", "12345"), ("email", "not-an-email"), ("blood_group", "Z+"),
])
def test_profile_formats_are_checked(client, world, field, value):
    r = client.patch("/api/profile", headers=_login(client), json={**GENERAL, field: value})
    assert r.status_code == 400


def test_bank_section_is_shown_to_the_trainer_but_kept_by_their_admin(client, world):
    tr = db.session.query(Trainer).filter_by(full_name="VT").one()
    tr.beneficiary_name, tr.bank_name, tr.ifsc_code = "VT", "Demo Bank", "DEMO0123456"
    tr.account_number, tr.pan_number, tr.gross_salary, tr.deduction_epf = "123456789012", "ABCDE1234F", 25000, 1800
    db.session.commit()
    h = _login(client)
    body = client.get("/api/profile", headers=h).get_json()
    assert (body["account_number"], body["pan_number"], body["ifsc_code"]) == ("XXXXXXXX9012", "XXXXXX234F", "DEMO0123456")
    assert body["net_salary"] == 23200 and body["read_only_sections"] == ["bank"]
    # the trainer can't change any of it
    for change in ({"bank_name": "Other Bank"}, {"account_number": "999988887777"}, {"gross_salary": 90000}):
        r = client.patch("/api/profile", headers=h, json=change)
        assert r.status_code == 400 and "kept by your admin" in r.get_json()["message"], change
    # ... while other sections still save (the bank details sent back as shown are no change)
    r = client.patch("/api/profile", headers=h, json={**GENERAL, "bank_name": "Demo Bank", "account_number": "XXXXXXXX9012"})
    assert r.status_code == 200, r.get_json()
    assert client.get("/api/profile", headers=h).get_json()["bank_name"] == "Demo Bank"


def test_profile_lists_and_total_experience(client, world):
    h = _login(client)
    bad = client.patch("/api/profile", headers=h, json={"experiences": [
        {"organisation_name": "Old Co", "date_of_joining": "2015-01-01", "date_of_resignation": "2014-01-01"}]})
    assert bad.status_code == 400
    r = client.patch("/api/profile", headers=h, json={
        "experiences": [{"organisation_name": "Old Co", "date_of_joining": "2015-01-01",
                         "date_of_resignation": "2017-01-01", "job_type": "Full Time"}],
        "qualifications": [{"qualification": "Graduation", "course": "B.Tech", "passing_year": 2012}, {}],
    })
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert [q["course"] for q in body["qualifications"]] == ["B.Tech"]   # the blank row is dropped
    assert body["total_experience_years"] == 2.0                          # no joining date on record yet


def test_a_photo_can_be_added_before_the_rest(client, world):
    r = client.patch("/api/profile", headers=_login(client), json={"photo_url": "uploads/abc/me.png"})
    assert r.status_code == 200, r.get_json()


def test_personal_details_stay_off_the_trainer_list(client, world):
    h = _login(client)
    client.patch("/api/profile", headers=h, json=GENERAL)
    rows = client.get("/api/trainers", headers=h).get_json()["data"]
    assert rows and all("aadhaar_number" not in r and "dob" not in r and "account_number" not in r for r in rows)


def test_only_trainers_have_a_profile(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa2@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    assert client.get("/api/profile", headers=_login(client, email="oa2@x.com")).status_code == 404


# ------------------------------------------------------ principal endorsement
def _as(client, email):
    """Switch who is logged in. (The fixture's app context outlives each
    request, so the user cached on `g` must be dropped between logins.)"""
    from flask import g
    g.pop("current_user", None)
    return _login(client, email=email)


@pytest.fixture
def principal(world):
    pr = User(organisation_id=world["org"].id, full_name="PR", email="pr@x.com", role="PR",
              school_id=world["school"].id)
    pr.set_password("Password@123")
    db.session.add(pr)
    db.session.commit()
    return pr


def _endorsable(client, world, kind):
    _school_located(world)
    url, body = ("/api/class-attendance", _class(world)) if kind == "class" else ("/api/attendance", _day(world))
    r = _save(client, url, body)
    assert r.status_code == 201, r.get_json()
    return url, r.get_json()["id"]


@pytest.mark.parametrize("kind", ["class", "daily"])
def test_principal_endorses_and_it_becomes_final(client, world, principal, kind):
    url, rid = _endorsable(client, world, kind)
    route = "class-attendance" if kind == "class" else "attendance"
    h_pr = _as(client, "pr@x.com")
    r = client.post(f"/api/workflow/{route}/{rid}/endorse", headers=h_pr, json={"decision": "endorsed"})
    assert r.status_code == 200, r.get_json()
    h_vt = _as(client, "vt@x.com")
    edit = client.patch(f"{url}/{rid}", headers=h_vt, json={"comment": "late change", "details": "late change"})
    assert edit.status_code == 403


def test_attendance_can_only_be_verified(client, world, principal):
    url, rid = _endorsable(client, world, "class")
    h_pr = _as(client, "pr@x.com")
    r = client.post(f"/api/workflow/class-attendance/{rid}/endorse", headers=h_pr,
                    json={"decision": "returned", "remarks": "Wrong section"})
    assert r.status_code == 400
    ok = client.post(f"/api/workflow/class-attendance/{rid}/endorse", headers=h_pr, json={"decision": "endorsed"})
    assert ok.get_json()["endorsement_status"] == "endorsed"
    # verifying twice is refused, so the first verifier and time are kept
    again = client.post(f"/api/workflow/class-attendance/{rid}/endorse", headers=h_pr, json={"decision": "endorsed"})
    assert again.status_code == 409


def test_trainer_cannot_endorse(client, world, principal):
    url, rid = _endorsable(client, world, "class")
    r = client.post(f"/api/workflow/class-attendance/{rid}/endorse", headers=_as(client, "vt@x.com"),
                    json={"decision": "endorsed"})
    assert r.status_code == 403


def test_principal_is_read_only_otherwise(client, world, principal):
    h = _as(client, "pr@x.com")
    assert client.get("/api/students", headers=h).status_code == 200
    assert client.get("/api/feedback", headers=h).status_code == 200
    assert client.post("/api/feedback", headers=h, json={"subject": "x", "school_id": str(world["school"].id)}).status_code == 403
    assert client.post("/api/guest-lectures", headers=h, json={}).status_code == 403
    cards = [c["key"] for c in client.get("/api/dashboard/summary", headers=h).get_json()["cards"]]
    assert cards[:2] == ["pending_endorsement", "class_pending_endorsement"]


# ---------------------------------------------------------- principal profile
@pytest.fixture
def principal_record(world, principal):
    from app.models.geography import Principal
    rec = Principal(organisation_id=world["org"].id, full_name="PR", email="pr@x.com",
                    linked_school_id=world["school"].id, user_id=principal.id,
                    designation="Principal", employee_id="EMP-1", date_of_joining=date(2021, 6, 15))
    db.session.add(rec)
    db.session.commit()
    return rec


PR_GENERAL = {"full_name": "PR", "designation": "Principal", "dob": "1975-03-10", "gender": "Male",
              "mobile": "9876501234", "email": "pr@example.com", "father_name": "S. Rao"}


def _mine(client, email):
    return client.get("/api/me/notifications?page_size=50", headers=_as(client, email)).get_json()


def test_notifications_reach_the_right_people(client, world, principal, principal_record):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()

    # the trainer marks attendance -> the principal is asked to verify it
    _as(client, "vt@x.com")
    url, rid = _endorsable(client, world, "daily")
    pr_box = _mine(client, "pr@x.com")
    assert pr_box["unread"] == 1 and pr_box["data"][0]["category"] == "attendance"
    assert "endorsement_status=submitted" in pr_box["data"][0]["link"]
    assert _mine(client, "vt@x.com")["unread"] == 0                 # nobody hears about their own action
    # ... verifies it -> the trainer hears
    client.post(f"/api/workflow/attendance/{rid}/endorse", headers=_as(client, "pr@x.com"), json={"decision": "endorsed"})
    vt_box = _mine(client, "vt@x.com")
    assert vt_box["unread"] == 1 and vt_box["data"][0]["title"] == "Attendance verified"

    # the principal raises an issue -> org admins; resolved -> the principal
    issue = client.post("/api/principal-issues", headers=_as(client, "pr@x.com"), json={
        "reporting_date": date.today().isoformat(), "details": "Roof leaks"}).get_json()
    oa_box = _mine(client, "oa@x.com")
    assert any(n["category"] == "issue" and f"_school={world['school'].id}" in n["link"] for n in oa_box["data"])
    r = client.post(f"/api/workflow/principal-issues/{issue['id']}/transition", headers=_as(client, "oa@x.com"),
                    json={"workflow_status": "resolved", "resolution_note": "Roof fixed"})
    assert r.status_code == 200, r.get_json()
    assert any(n["title"] == "Your issue has been resolved" for n in _mine(client, "pr@x.com")["data"])

    # equipment and its upkeep: org admins hear of both; the trainer hears of status changes
    eq = client.post("/api/equipment", headers=_as(client, "vt@x.com"), json=_equipment(world)).get_json()
    m = client.post("/api/equipment-maintenance", headers=_as(client, "vt@x.com"), json={
        "equipment_id": eq["id"], "date": date.today().isoformat(), "issue": "Won't start",
        "maintenance_status": "Reported"}).get_json()
    cats = [n["category"] for n in _mine(client, "oa@x.com")["data"]]
    assert "equipment" in cats and "maintenance" in cats
    client.post(f"/api/workflow/equipment-maintenance/{m['id']}/status", headers=_as(client, "oa@x.com"),
                json={"maintenance_status": "Under Progress"})
    assert any(n["category"] == "maintenance" and "Under Progress" in n["title"] for n in _mine(client, "vt@x.com")["data"])

    # reading them
    box = _mine(client, "oa@x.com")
    client.post(f"/api/me/notifications/{box['data'][0]['id']}/read", headers=_as(client, "oa@x.com"))
    assert _mine(client, "oa@x.com")["unread"] == box["unread"] - 1
    client.post("/api/me/notifications/read-all", headers=_as(client, "oa@x.com"))
    assert _mine(client, "oa@x.com")["unread"] == 0
    # nobody can mark someone else's
    other = _mine(client, "vt@x.com")["data"][0]["id"]
    assert client.post(f"/api/me/notifications/{other}/read", headers=_as(client, "oa@x.com")).status_code == 404


def test_org_admin_adds_only_master_data(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _as(client, "oa@x.com")
    res = client.get("/api/meta/bootstrap", headers=h).get_json()["resources"]
    for view_only in ("attendance", "class-attendance", "issues", "field-visits", "guest-lectures",
                      "equipment", "equipment-maintenance", "assessments", "ojt-placements"):
        assert res[view_only]["can_write"] is False, view_only
    for master in ("schools", "labs", "trainers", "principals", "districts", "job-roles"):
        assert res[master]["can_write"] is True, master
    assert client.post("/api/equipment", headers=h, json=_equipment(world)).status_code == 403


def test_org_admin_edits_what_they_add_but_not_what_records_depend_on(client, world):
    """An org admin edits the Master Data they add. A field other records
    already depend on stays as it is - a lab's school, trade and job roles once
    it has students, a school's district once it has a lab, a district's state
    once it has schools, a job role's sector and band once in use, a year's
    name once records carry it - and the edit form is told which, and why."""
    from app.models.geography import State
    from app.models.masters import AcademicYear, JobRole
    from app.models.lab import Lab
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    school = world["school"]
    school.board, school.email, school.phone, school.address = "CBSE", "sch@x.com", "02012345678", "Somewhere"
    world["students"][0].academic_year = "2025-26"      # records carry the year's name
    other_state = State(organisation_id=world["org"].id, name="S2")
    spare_9_10 = JobRole(organisation_id=world["org"].id, name="Spare", sector_id=world["lab"].sector_id, class_band="9-10")
    db.session.add_all([other_state, spare_9_10])
    db.session.flush()
    empty_lab = Lab(organisation_id=world["org"].id, name="Empty Lab", school_id=school.id,
                    sector_id=world["lab"].sector_id, job_role_9_10_id=world["jr_low"].id,
                    job_role_11_12_id=world["jr_high"].id)
    db.session.add(empty_lab)
    db.session.commit()
    h = _as(client, "oa@x.com")
    res = client.get("/api/meta/bootstrap", headers=h).get_json()["resources"]
    for master in ("states", "districts", "schools", "labs", "academic-years", "sectors", "job-roles",
                   "social-categories", "principals", "trainers"):
        assert res[master]["can_edit"] is True, master
    assert res["org-issues"]["can_edit"] is False          # a raised issue stays as raised

    lab, district, year = world["lab"], school.district_id, db.session.query(AcademicYear).filter_by(label="2025-26").one()
    patch = lambda url, body: client.patch(url, headers=h, json=body)
    # free fields change
    assert patch(f"/api/labs/{lab.id}", {"name": "Renamed Lab"}).status_code == 200
    assert patch(f"/api/schools/{school.id}", {"name": "Renamed School"}).status_code == 200
    assert patch(f"/api/job-roles/{world['jr_low'].id}", {"name": "DDEO (renamed)"}).status_code == 200
    # ... locked ones don't, with the reason
    r = patch(f"/api/labs/{lab.id}", {"job_role_9_10_id": str(spare_9_10.id)})
    assert r.status_code == 400 and "students or trainers" in r.get_json()["message"]
    assert patch(f"/api/schools/{school.id}", {"district_id": str(district)}).status_code == 200   # unchanged: fine
    assert patch(f"/api/districts/{district}", {"state_id": str(other_state.id)}).status_code == 400
    assert patch(f"/api/job-roles/{world['jr_low'].id}", {"class_band": "11-12"}).status_code == 400
    assert patch(f"/api/academic-years/{year.id}", {"label": "2025-27"}).status_code == 400
    # a lab nobody uses yet can still be set up differently
    assert patch(f"/api/labs/{empty_lab.id}", {"job_role_9_10_id": str(spare_9_10.id)}).status_code == 200
    # the edit form is told which fields are locked, and why
    locked = client.get(f"/api/labs/{lab.id}", headers=h).get_json()["locked_fields"]
    assert set(locked) == {"school_id", "sector_id", "job_role_9_10_id", "job_role_11_12_id"}
    assert client.get(f"/api/labs/{empty_lab.id}", headers=h).get_json()["locked_fields"] == {}


def test_org_admin_resolves_issues_and_maintenance(client, world):
    from app.models.operations import VTIssue
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    issue = VTIssue(organisation_id=world["org"].id, lab_id=world["lab"].id, reporting_date=date.today(),
                    details="Projector cable missing", created_by=vt.id)
    db.session.add(issue)
    db.session.commit()
    h = _as(client, "oa@x.com")
    row = next(r for r in client.get("/api/issues", headers=h).get_json()["data"] if r["id"] == str(issue.id))
    assert row["trainer_name"] == "VT" and row["school_name"] == world["school"].name      # filled in on the form
    url = f"/api/workflow/issues/{issue.id}/transition"
    assert client.post(url, headers=h, json={"workflow_status": "resolved"}).status_code == 400   # needs a resolution
    r = client.post(url, headers=h, json={"workflow_status": "resolved", "resolution_note": "New cable fitted"})
    assert r.status_code == 200, r.get_json()
    assert any(n["title"] == "Your issue has been resolved" for n in _mine(client, "vt@x.com")["data"])

    eq = client.post("/api/equipment", headers=_as(client, "vt@x.com"), json=_equipment(world)).get_json()
    m = client.post("/api/equipment-maintenance", headers=_as(client, "vt@x.com"), json={
        "equipment_id": eq["id"], "date": date.today().isoformat(), "issue": "No display",
        "maintenance_status": "Reported"}).get_json()
    murl = f"/api/workflow/equipment-maintenance/{m['id']}/status"
    h = _as(client, "oa@x.com")
    assert client.post(murl, headers=h, json={"maintenance_status": "Resolved"}).status_code == 400
    r = client.post(murl, headers=h, json={"maintenance_status": "Resolved", "resolution": "Vendor replaced the board"})
    assert r.status_code == 200, r.get_json()
    listed = next(x for x in client.get("/api/equipment-maintenance", headers=h).get_json()["data"] if x["id"] == m["id"])
    assert (listed["maintenance_status"], listed["action"], listed["equipment_name"]) == ("Resolved", "Vendor replaced the board", "Desktop computer")
    assert any("Resolved" in n["title"] for n in _mine(client, "vt@x.com")["data"])
    # and back to open if it wasn't
    assert client.post(murl, headers=_as(client, "oa@x.com"), json={"maintenance_status": "Open"}).get_json()["maintenance_status"] == "Reported"


def test_a_trainer_editing_a_verified_student_sends_them_back(client, world, category):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    kid = _bulk(client, world, [_kid(category, 21)]).get_json()["students"][0]["id"]
    assert any(n["category"] == "verification" for n in _mine(client, "oa@x.com")["data"])   # new student to verify
    client.post(f"/api/workflow/students/{kid}/verify", headers=_as(client, "oa@x.com"), json={"verification_status": "verified"})
    client.post("/api/me/notifications/read-all", headers=_as(client, "oa@x.com"))
    # saving without a change keeps it verified; a real change sends it back
    same = client.get(f"/api/students/{kid}", headers=_as(client, "vt@x.com")).get_json()
    client.patch(f"/api/students/{kid}", headers=_as(client, "vt@x.com"), json={"father_name": same["father_name"]})
    assert db.session.get(Student, kid).verification_status == "verified"
    client.patch(f"/api/students/{kid}", headers=_as(client, "vt@x.com"), json={"father_name": "New Father"})
    assert db.session.get(Student, kid).verification_status == "pending"
    box = _mine(client, "oa@x.com")
    assert box["unread"] == 1 and "changed after verification" in box["data"][0]["body"]


def test_principal_profile_shows_their_school(client, world, principal_record):
    body = client.get("/api/profile", headers=_as(client, "pr@x.com")).get_json()
    assert body["posting"]["school_name"] == world["school"].name
    assert body["posting"]["trainers"] == ["VT"]
    assert {"full_name", "employee_id"} <= set(body["locked"])
    assert "aadhaar_number" not in body and "account_number" not in body   # not collected for principals


def test_principal_profile_sections(client, world, principal_record):
    h = _as(client, "pr@x.com")
    assert client.patch("/api/profile", headers=h, json={"designation": "Principal"}).status_code == 400
    r = client.patch("/api/profile", headers=h, json=PR_GENERAL)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["superannuation_date"] == "2035-03-31"           # turns 60 in March 2035
    assert client.patch("/api/profile", headers=h, json={"employee_id": "EMP-2"}).status_code == 400  # locked
    svc = client.patch("/api/profile", headers=h, json={"service_joining_date": "2000-07-01",
                                                        "highest_qualification": "Masters/Post-Graduation"})
    assert svc.status_code == 200, svc.get_json()
    assert svc.get_json()["total_service_years"] > 25
    hist = client.patch("/api/profile", headers=h, json={"postings": [
        {"school_name": "GSSS Old Town", "designation": "Lecturer", "from_date": "2000-07-01", "to_date": "2021-06-14"}]})
    assert [p["school_name"] for p in hist.get_json()["postings"]] == ["GSSS Old Town"]


def test_principal_personal_details_stay_off_the_principal_list(client, world, principal_record):
    client.patch("/api/profile", headers=_as(client, "pr@x.com"), json=PR_GENERAL)
    rows = client.get("/api/principals", headers=_as(client, "vt@x.com")).get_json()["data"]
    assert rows and all("dob" not in r and "father_name" not in r for r in rows)


# ------------------------------------------------ adding students in bulk
@pytest.fixture
def category(world):
    from app.models.masters import SocialCategory
    c = SocialCategory(organisation_id=world["org"].id, name="General")
    db.session.add(c)
    db.session.commit()
    return str(c.id)


def _kid(category, n, **extra):
    return {"first_name": f"Kid{n}", "last_name": "Test", "gender": "Female",
            "dob": "2012-05-01", "father_name": "Father", "mobile_primary": "9876500000",
            "social_category_id": category, "aadhaar_number": f"12341234{n:04d}", **extra}


def _bulk(client, world, students, **extra):
    return client.post("/api/students/bulk", headers=_login(client), json={
        "lab_id": str(world["lab"].id), "class_grade": "9", "section": "A", "students": students, **extra})


def test_trainer_adds_several_students_at_once(client, world, category):
    r = _bulk(client, world, [_kid(category, 1), _kid(category, 2, roll_number="9A-50")])
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["added"] == 2 and body["academic_year"]
    rolls = sorted(s["roll_number"] for s in body["students"])
    assert "9A-50" not in rolls and len(set(rolls)) == 2        # roll numbers are always given, never typed
    assert all(r.startswith("9A-") for r in rolls)
    listed = client.get("/api/students?class_grade=9&section=A&search=Kid1", headers=_login(client)).get_json()["data"][0]
    assert listed["aadhaar_number"] == "XXXXXXXX0001"            # never sent out whole
    assert listed["verification_status"] == "pending"
    assert listed["level"] == "Level 1"


def test_every_row_is_checked_and_nothing_saved_on_error(client, world, category):
    before = client.get("/api/students", headers=_login(client)).get_json()["pagination"]["total"]
    r = _bulk(client, world, [_kid(category, 3),
                              _kid(category, 4, father_name="", aadhaar_number="123"),
                              _kid(category, 5, aadhaar_number="123412340003")])   # same as row 1
    assert r.status_code == 400
    errors = {e["row"]: e["message"] for e in r.get_json()["errors"]}
    assert set(errors) == {2, 3}
    assert "Father's name" in errors[2] and "Aadhaar" in errors[2]
    assert "already registered" in errors[3]
    after = client.get("/api/students", headers=_login(client)).get_json()["pagination"]["total"]
    assert after == before


def test_admission_numbers_are_given_never_typed(client, world, category):
    from app.models.student import Student as S
    r = _bulk(client, world, [_kid(category, 1, admission_number="TYPED-1"), _kid(category, 2)])
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    prefix = body["academic_year"][:4]                              # the year the academic year starts
    assert [s["admission_number"] for s in body["students"]] == [f"{prefix}0001", f"{prefix}0002"]
    first, second = (s["id"] for s in body["students"])
    # nor changed afterwards: the edit is saved, the number stays
    h = _login(client)
    r = client.patch(f"/api/students/{first}", headers=h, json={"admission_number": "X1", "father_name": "New"})
    assert r.status_code == 200, r.get_json()
    assert db.session.get(S, first).admission_number == f"{prefix}0001"
    # a number typed in before they were automatic is stepped over, and a
    # deleted student's number is never given again (they can be restored)
    gone = db.session.get(S, second)
    gone.admission_number, gone.is_deleted = f"{prefix}0007", True
    db.session.commit()
    again = _bulk(client, world, [_kid(category, 3)]).get_json()["students"][0]
    assert again["admission_number"] == f"{prefix}0008"
    # one added on its own gets the next one too
    r = client.post("/api/students", headers=h, json=_new_student(world))
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["admission_number"] == f"{prefix}0009"


@pytest.mark.parametrize("change, message", [
    ({"class_grade": "8"}, "Class 9, 10, 11 or 12"),
    ({"section": "C"}, "section"),
])
def test_bulk_add_class_and_section_rules(client, world, category, change, message):
    r = _bulk(client, world, [_kid(category, 6)], **change)
    assert r.status_code == 400
    assert message in r.get_json()["message"]


def test_aadhaar_is_unique_and_stays_masked_when_editing(client, world, category):
    first = _bulk(client, world, [_kid(category, 7)]).get_json()["students"][0]["id"]
    dup = _bulk(client, world, [_kid(category, 8, aadhaar_number="123412340007")])
    assert dup.status_code == 400 and "already registered" in dup.get_json()["errors"][0]["message"]
    h = _login(client)   # a student's details stay editable by the trainer
    # the edit form sends back what it was shown - the stored number stays
    r = client.patch(f"/api/students/{first}", headers=h, json={"aadhaar_number": "XXXXXXXX0007", "father_name": "New Father"})
    assert r.status_code == 200, r.get_json()
    from app.models.student import Student as S
    assert db.session.get(S, first).aadhaar_number == "123412340007"
    assert client.patch(f"/api/students/{first}", headers=h, json={"aadhaar_number": "12"}).status_code == 400


def test_move_a_student_to_another_section(client, world, category):
    kid = _bulk(client, world, [_kid(category, 3)]).get_json()["students"][0]
    h = _login(client)
    r = client.post(f"/api/students/{kid['id']}/section", headers=h, json={"section": "B"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["section"] == "B" and r.get_json()["roll_number"].startswith("9B-")
    assert client.post(f"/api/students/{kid['id']}/section", headers=h, json={"section": "Z"}).status_code == 400
    assert client.post(f"/api/students/{kid['id']}/section", headers=h, json={"section": "B"}).status_code == 400


def test_bulk_add_into_class_10(client, world, category):
    r = _bulk(client, world, [_kid(category, 11)], class_grade="10")
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["students"][0]["roll_number"].startswith("10A-")


def test_only_trainers_bulk_add(client, world, principal, category):
    r = client.post("/api/students/bulk", headers=_as(client, "pr@x.com"), json={
        "lab_id": str(world["lab"].id), "class_grade": "9", "section": "A", "students": [_kid(category, 9)]})
    assert r.status_code == 403


def test_promotion_keeps_the_year_that_ended(client, world):
    a, b, c = _class_of(world)
    s_a = db.session.get(Student, a)
    s_a.roll_number, s_a.section = "9A-07", "A"
    db.session.commit()
    client.post("/api/promotion", headers=_login(client), json={
        "from_year": "2024-25", "class_grade": "9", "promote": [a]})
    h = _login(client)
    hist = client.get(f"/api/promotion/history/{a}", headers=h).get_json()
    assert hist["current"]["class_grade"] == "10" and hist["current"]["academic_year"] == "2025-26"
    year = hist["years"][0]
    assert (year["academic_year"], year["class_grade"], year["roll_number"]) == ("2024-25", "9", "9A-07")
    assert year["outcome"] == "Promoted" and year["job_role"] == world["jr_low"].name
    assert year["snapshot"]["class_grade"] == "9"                 # the whole record as it was
    assert year["snapshot"]["academic_year"] == "2024-25"


# ------------------------------------------------------------ principal issues
def test_principal_raises_an_issue_but_cannot_change_it(client, world, principal_record):
    h = _as(client, "pr@x.com")
    boot = client.get("/api/meta/bootstrap", headers=h).get_json()
    assert boot["resources"]["principal-issues"]["can_write"] is True
    assert boot["resources"]["principal-issues"]["can_edit"] is False
    assert "issues" not in boot["resources"]                     # trainers' issues go to the admins
    r = client.post("/api/principal-issues", headers=h, json={
        "reporting_date": date.today().isoformat(), "reporting_time": "11:15", "details": "Roof leaks in Room 4"})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["school_id"] == str(world["school"].id) and body["workflow_status"] == "open"
    assert client.patch(f"/api/principal-issues/{body['id']}", headers=h, json={"details": "x"}).status_code == 403
    assert client.delete(f"/api/principal-issues/{body['id']}", headers=h).status_code == 403
    assert client.get("/api/issues", headers=h).status_code == 403
    assert client.post("/api/principal-issues", headers=h, json={"reporting_date": date.today().isoformat(),
                                                                  "details": " "}).status_code == 400


def test_trainers_do_not_see_principal_issues(client, world):
    assert client.get("/api/principal-issues", headers=_login(client)).status_code == 403



# ------------------------------------------------ sections (trainer, add students)
def _section(client, world, path, **body):
    return client.post(f"/api/students/sections{path}", headers=_login(client),
                       json={"lab_id": str(world["lab"].id), "class_grade": "9", **body})


def test_trainer_adds_and_removes_a_section(client, world):
    r = _section(client, world, "", section="c")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["sections"] == ["A", "B", "C"]
    assert _section(client, world, "", section="C").status_code == 400          # already there
    assert _section(client, world, "", section="TOO-LONG").status_code == 400
    # section A has students - it can't go; the new, empty C can
    busy = _section(client, world, "/remove", section="A")
    assert busy.status_code == 400 and "still has" in busy.get_json()["message"]
    gone = _section(client, world, "/remove", section="C")
    assert gone.status_code == 200 and gone.get_json()["sections"] == ["A", "B"]
    boot = client.get("/api/meta/bootstrap", headers=_login(client)).get_json()
    lab = next(l for l in boot["options"]["labs"] if l["value"] == str(world["lab"].id))
    assert lab["sections"]["9"] == ["A", "B"]


def test_a_class_keeps_its_last_section(client, world):
    lab = world["lab"]
    lab.sections_10 = "A"
    db.session.commit()
    r = client.post("/api/students/sections/remove", headers=_login(client),
                    json={"lab_id": str(lab.id), "class_grade": "10", "section": "A"})
    assert r.status_code == 400 and "at least one section" in r.get_json()["message"]


def test_year_filter_offers_recent_years(client, world):
    years = client.get("/api/meta/bootstrap", headers=_login(client)).get_json()["options"]["year_labels"]
    assert "2025-26" in years and len(years) >= 5
    assert years == sorted(years, reverse=True)


def test_trainer_uploads_their_monthly_attendance_mapp(client, world, principal):
    """Upload MAPP: a PDF for an academic year and a month - not a month still
    to come; each trainer sees only their own."""
    from app.models.masters import AcademicYear
    today = date.today()
    first = today.year if today.month >= 4 else today.year - 1          # this academic year: April to March
    this_year, next_year = f"{first}-{(first + 1) % 100:02d}", f"{first + 1}-{(first + 2) % 100:02d}"
    db.session.add_all([AcademicYear(organisation_id=world["org"].id, label=this_year, start_date=date(first, 4, 1)),
                        AcademicYear(organisation_id=world["org"].id, label=next_year, start_date=date(first + 1, 4, 1))])
    other = User(organisation_id=world["org"].id, full_name="VT Two", email="vt2@x.com", role="VT",
                 school_id=world["school"].id)
    other.set_password("Password@123")
    db.session.add(other)
    db.session.flush()
    other.labs.append(world["lab"])                                  # same lab, a colleague
    db.session.add(Trainer(organisation_id=world["org"].id, full_name="VT Two", school_id=world["school"].id,
                           lab_id=world["lab"].id, job_role_ids=str(world["jr_low"].id), user_id=other.id))
    db.session.commit()

    h = _as(client, "vt@x.com")
    month = str(today.month)
    good = {"academic_year": this_year, "month": month, "document_url": "uploads/x/MAPP.pdf"}
    assert client.post("/api/mapp", headers=h, json={**good, "document_url": "uploads/x/mapp.jpg"}).status_code == 400
    r = client.post("/api/mapp", headers=h, json={**good, "document_url": None})
    assert r.status_code == 400 and "The PDF" in r.get_json()["message"]
    # this academic year only
    r = client.post("/api/mapp", headers=h, json={**good, "academic_year": next_year, "month": "4"})
    assert r.status_code == 400 and "this academic year" in r.get_json()["message"]
    if today.month != 3:            # a month of this year still to come (March has none after it)
        r = client.post("/api/mapp", headers=h, json={**good, "month": str(today.month % 12 + 1)})
        assert r.status_code == 400 and "hasn't started" in r.get_json()["message"]
    if today.month != 4:            # an earlier month of this year (April has none before it)
        r = client.post("/api/mapp", headers=h, json={**good, "month": str((today.month - 2) % 12 + 1)})
        assert r.status_code == 201, r.get_json()
    r = client.post("/api/mapp", headers=h, json=good)                               # this month: fine
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["month_label"] == f"{today:%B} {today.year}" and r.get_json()["uploaded_by"] == "VT"
    from app.models.operations import MonthlyAttendanceReport
    assert db.session.get(MonthlyAttendanceReport, r.get_json()["id"]).lab_id == world["lab"].id   # filed for the class

    # the list, by year and month - their own only
    mine = client.get(f"/api/mapp?academic_year={this_year}&month={month}", headers=h).get_json()["data"]
    assert [x["id"] for x in mine] == [r.get_json()["id"]] and mine[0]["uploaded_on"]
    assert client.get(f"/api/mapp?month={today.month % 12 + 1}", headers=h).get_json()["data"] == []
    assert client.get("/api/mapp", headers=_as(client, "vt2@x.com")).get_json()["data"] == []
    assert client.get(f"/api/mapp/{mine[0]['id']}", headers=_as(client, "vt2@x.com")).status_code in (403, 404)
    # nobody changes or removes one, and it's the trainer's page alone
    assert client.patch(f"/api/mapp/{mine[0]['id']}", headers=h, json={"month": "8"}).status_code == 403
    assert client.get("/api/mapp", headers=_as(client, "pr@x.com")).status_code == 403


def test_principal_verifies_many_attendance_records_at_once(client, world, principal):
    """Tick several, Verify All: each checked like a single verify; ones that
    can't be are skipped; the trainer hears once for all of theirs."""
    _, rid = _endorsable(client, world, "daily")
    first = db.session.get(DailyAttendance, rid)
    more = [DailyAttendance(organisation_id=first.organisation_id, school_id=first.school_id, lab_id=first.lab_id,
                            trainer_id=first.trainer_id, academic_year=first.academic_year,
                            attendance_time=first.attendance_time, created_by=first.created_by,
                            date=first.date - timedelta(days=d), endorsement_status=status)
            for d, status in ((1, "submitted"), (2, "submitted"), (3, "endorsed"))]
    db.session.add_all(more)
    db.session.commit()
    ids = [rid] + [str(m.id) for m in more] + ["not-an-id"]

    url = "/api/workflow/attendance/endorse-bulk"
    assert client.post(url, headers=_as(client, "vt@x.com"), json={"ids": ids}).status_code == 403   # principals only
    h = _as(client, "pr@x.com")
    assert client.post(url, headers=h, json={"ids": []}).status_code == 400
    r = client.post(url, headers=h, json={"ids": ids})
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"verified": 3, "skipped": 2}           # already verified + not an id
    assert {a.endorsement_status for a in db.session.query(DailyAttendance)} == {"endorsed"}
    told = [n for n in _mine(client, "vt@x.com")["data"] if n["category"] == "attendance"]
    assert len(told) == 1 and told[0]["title"] == "3 attendance records verified"
    # nothing left to verify the second time
    assert client.post(url, headers=_as(client, "pr@x.com"), json={"ids": ids}).get_json() == {"verified": 0, "skipped": 5}


def test_attendance_pages_hold_whole_days(client, world, principal):
    """A trainer's day - Punch In then Punch Out - is never split across pages,
    and paging counts days; a day with no Punch Out still has its own page."""
    from datetime import time as clock
    tr = db.session.query(Trainer).first()
    other = Trainer(organisation_id=world["org"].id, full_name="VT Two", school_id=world["school"].id,
                    lab_id=world["lab"].id, job_role_ids=str(world["jr_high"].id))
    db.session.add(other)
    db.session.flush()
    base = dict(organisation_id=world["org"].id, school_id=world["school"].id, lab_id=world["lab"].id,
                academic_year="2025-26")
    today = date.today()
    recs = [  # (trainer, days ago, punch, time) - added out of order on purpose
        (tr, 0, "out", clock(16, 5)), (other, 0, "in", clock(9)), (tr, 1, "in", clock(9, 2)),
        (tr, 0, "in", clock(8, 50)), (tr, 1, "out", clock(15)), (other, 0, "out", clock(15, 30)),
    ]
    db.session.add_all([DailyAttendance(**base, trainer_id=t.id, date=today - timedelta(days=d),
                                        punch=p, attendance_time=at) for t, d, p, at in recs])
    gone = DailyAttendance(**base, trainer_id=other.id, date=today - timedelta(days=1), punch="in",
                           attendance_time=clock(9), is_deleted=True)
    db.session.add(gone)
    db.session.commit()

    h = _as(client, "pr@x.com")
    seen = []
    for page in (1, 2, 3):
        body = client.get(f"/api/attendance?page={page}&page_size=1", headers=h).get_json()
        assert body["pagination"]["total"] == 3 and body["pagination"]["pages"] == 3
        days = {(r["date"], r["trainer_id"]) for r in body["data"]}
        assert len(days) == 1, body["data"]                    # one whole day per page
        assert [r["punch"] for r in body["data"]] == ["in", "out"]
        seen.append(body["data"][0]["date"])
    assert seen[0] == seen[1] == today.isoformat() and seen[2] < seen[0]     # newest first
    # a notification's record opens on the page with its day
    target = db.session.query(DailyAttendance).filter_by(trainer_id=tr.id, punch="out",
                                                         date=today - timedelta(days=1)).one()
    body = client.get(f"/api/attendance?page_size=1&focus={target.id}", headers=h).get_json()
    assert body["focus"] == {"id": str(target.id), "found": True, "page": 3}
    assert client.get("/api/attendance?focus=nonsense", headers=h).get_json()["focus"]["found"] is False
    # filters still apply - here, one trainer's days
    mine = client.get(f"/api/attendance?trainer_id={tr.id}", headers=h).get_json()
    assert mine["pagination"]["total"] == 2 and {r["trainer_id"] for r in mine["data"]} == {str(tr.id)}
    assert [r["punch"] for r in mine["data"]] == ["in", "out", "in", "out"]
    # a trainer sees only their own days - not a colleague's in the same lab
    vt = _as(client, "vt@x.com")
    own = client.get("/api/attendance", headers=vt).get_json()
    assert own["pagination"]["total"] == 2 and {r["trainer_id"] for r in own["data"]} == {str(tr.id)}
    theirs = db.session.query(DailyAttendance).filter_by(trainer_id=other.id, is_deleted=False).first()
    assert client.get(f"/api/attendance/{theirs.id}", headers=vt).status_code in (403, 404)

    # class attendance the same way
    _as(client, "vt@x.com")
    _, cid = _endorsable(client, world, "class")
    r = client.post("/api/workflow/class-attendance/endorse-bulk", headers=_as(client, "pr@x.com"), json={"ids": [cid]})
    assert r.get_json() == {"verified": 1, "skipped": 0}


def test_trainers_issue_goes_to_the_org_admin_and_district_manager_either_resolves(client, world):
    """A trainer logs an issue: the org admin and the district's manager are
    both told, both see it, and either one resolves it - then the other's
    notice says so, and the trainer hears it's done."""
    from app.models.geography import District
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    dm = User(organisation_id=world["org"].id, full_name="Dev DM", email="dm@x.com", role="DM")
    for u in (oa, dm):
        u.set_password("Password@123")
    dm.districts.append(db.session.get(District, world["school"].district_id))
    db.session.add_all([oa, dm])
    db.session.commit()
    _as(client, "vt@x.com")
    first = _save(client, "/api/issues", _issue(world)).get_json()
    for email in ("oa@x.com", "dm@x.com"):
        assert any(f"focus={first['id']}" in n["link"] for n in _mine(client, email)["data"]), email
    h = _as(client, "dm@x.com")
    assert "issues" in client.get("/api/meta/bootstrap", headers=h).get_json()["resources"]
    assert first["id"] in {r["id"] for r in client.get("/api/issues", headers=h).get_json()["data"]}
    # the district manager resolves it ...
    done = {"workflow_status": "resolved", "resolution_note": "Fixed"}
    r = client.post(f"/api/workflow/issues/{first['id']}/transition", headers=h, json=done)
    assert r.status_code == 200, r.get_json()
    # ... so the org admin's notice says so, and it can't be resolved twice
    n = next(n for n in _mine(client, "oa@x.com")["data"] if f"focus={first['id']}" in n["link"])
    assert n["title"].startswith("Resolved") and "Dev DM" in n["body"]
    assert client.post(f"/api/workflow/issues/{first['id']}/transition", headers=_as(client, "oa@x.com"),
                       json=done).status_code == 409
    assert any(x["title"] == "Your issue has been resolved" for x in _mine(client, "vt@x.com")["data"])
    # the org admin resolves the next one just the same
    _as(client, "vt@x.com")
    second = _save(client, "/api/issues", _issue(world)).get_json()
    assert client.post(f"/api/workflow/issues/{second['id']}/transition", headers=_as(client, "oa@x.com"),
                       json=done).status_code == 200
    n = next(n for n in _mine(client, "dm@x.com")["data"] if f"focus={second['id']}" in n["link"])
    assert n["title"].startswith("Resolved")


def test_department_login_reads_its_lists_and_changes_nothing(client, world, principal, principal_record):
    """A department login reads students, daily and class attendance, lab
    equipment (with its current status), assessments, OJT, field visits and
    guest lectures in its districts - every detail, changing nothing - and has
    a dashboard of them. No issues of any kind, no maintenance log, no notifications."""
    from app.models.geography import District
    from app.models.operations import LabEquipment, EquipmentMaintenance
    dept = User(organisation_id=world["org"].id, full_name="Dept", email="dept@x.com", role="DEPT")
    dept.set_password("Password@123")
    dept.districts.append(db.session.get(District, world["school"].district_id))
    db.session.add(dept)
    org, school, lab = world["org"].id, world["school"].id, world["lab"].id
    fine = LabEquipment(organisation_id=org, school_id=school, lab_id=lab, name="Printer")
    broken = LabEquipment(organisation_id=org, school_id=school, lab_id=lab, name="Desktop")
    db.session.add_all([fine, broken])
    db.session.flush()
    db.session.add_all([
        EquipmentMaintenance(organisation_id=org, equipment_id=fine.id, date=date.today() - timedelta(days=9),
                             issue="Paper jam", maintenance_status="Resolved"),
        EquipmentMaintenance(organisation_id=org, equipment_id=broken.id, date=date.today(),
                             issue="No display", maintenance_status="Under Progress"),
    ])
    db.session.commit()
    h = _as(client, "dept@x.com")
    lists = {"students", "attendance", "class-attendance", "equipment", "assessments",
             "ojt-placements", "field-visits", "guest-lectures"}
    res = client.get("/api/meta/bootstrap", headers=h).get_json()["resources"]
    assert set(res) == lists | {"dept-issues"}          # ... and their own issues
    assert all(not v["can_write"] and not v["can_edit"] for k, v in res.items() if k in lists)
    assert res["dept-issues"]["can_write"] and not res["dept-issues"]["can_edit"]
    for name in lists:
        assert client.get(f"/api/{name}?school_id={school}", headers=h).status_code == 200, name
    # every detail of a record
    sid = str(world["students"][0].id)
    assert client.get(f"/api/students/{sid}", headers=h).status_code == 200
    assert client.get(f"/api/promotion/history/{sid}", headers=h).status_code == 200
    # lab equipment with its current status
    eq = {r["name"]: r["current_status"] for r in
          client.get(f"/api/equipment?school_id={school}", headers=h).get_json()["data"]}
    assert eq == {"Printer": "Working", "Desktop": "Under Progress"}
    assert client.get(f"/api/equipment/{broken.id}", headers=h).status_code == 200
    # ... and change nothing
    assert client.post("/api/students", headers=h, json={"first_name": "X"}).status_code == 403
    assert client.patch(f"/api/students/{sid}", headers=h, json={"first_name": "X"}).status_code == 403
    assert client.post("/api/equipment", headers=h, json={"name": "X", "lab_id": str(lab)}).status_code == 403
    assert client.patch(f"/api/equipment/{fine.id}", headers=h, json={"name": "X"}).status_code == 403
    assert client.post(f"/api/workflow/students/{sid}/verify", headers=h,
                       json={"verification_status": "verified"}).status_code == 403
    assert client.post(f"/api/workflow/equipment-maintenance/{broken.id}/status", headers=h,
                       json={"maintenance_status": "Resolved"}).status_code == 403
    assert client.get("/api/promotion/options", headers=h).status_code == 403
    # its dashboard: numbers about those lists only
    cards = {c["key"]: c["value"] for c in client.get("/api/dashboard/summary", headers=h).get_json()["cards"]}
    assert set(cards) == {"students", "attendance", "endorsed", "class_attendance", "assessments", "placements",
                          "field_visits", "guest_lectures", "equipment", "equipment_under_repair"}
    assert cards["equipment"] == 2 and cards["equipment_under_repair"] == 1
    assert cards["students"] == len(world["students"])
    # no issues, no maintenance log, no master data, no user admin
    for other in ("issues", "principal-issues", "org-issues", "equipment-maintenance", "schools", "labs",
                  "trainers", "principals", "districts", "employers", "diaries", "notifications"):
        assert client.get(f"/api/{other}", headers=h).status_code == 403, other
    assert client.get("/api/users", headers=h).status_code == 403
    # a principal's issue in their district is not theirs to hear of or resolve
    issue = client.post("/api/principal-issues", headers=_as(client, "pr@x.com"), json={
        "reporting_date": date.today().isoformat(), "details": "Lab door broken"}).get_json()
    assert _mine(client, "dept@x.com")["data"] == []
    assert client.post(f"/api/workflow/principal-issues/{issue['id']}/transition", headers=_as(client, "dept@x.com"),
                       json={"workflow_status": "resolved", "resolution_note": "x"}).status_code == 403


def test_department_issue_goes_only_to_the_org_admin_who_resolves_it(client, world):
    """A department login raises an issue with just its description - the date
    and time are filled in. Only the org admin is told (not the district
    manager, not the super admin), only the org admin resolves it, and the
    department login hears when it's resolved. Each sees only their own."""
    from datetime import datetime, timedelta
    from app.models.geography import District
    district = db.session.get(District, world["school"].district_id)
    org = world["org"].id
    people = [User(full_name="SA", email="sa@x.com", role="SA"),
              User(organisation_id=org, full_name="OA", email="oa@x.com", role="OA"),
              User(organisation_id=org, full_name="DM", email="dm@x.com", role="DM"),
              User(organisation_id=org, full_name="Asha Dept", email="dept@x.com", role="DEPT"),
              User(organisation_id=org, full_name="Other Dept", email="dept2@x.com", role="DEPT")]
    for u in people:
        u.set_password("Password@123")
        if u.role in ("DM", "DEPT"):
            u.districts.append(district)
    db.session.add_all(people)
    db.session.commit()
    h = _as(client, "dept@x.com")
    assert client.post("/api/dept-issues", headers=h, json={"details": "  "}).status_code == 400
    r = client.post("/api/dept-issues", headers=h, json={"details": "Need the Pune lab report",
                                                          "reporting_date": "2020-01-01"})
    assert r.status_code == 201, r.get_json()
    issue = r.get_json()
    india = datetime.utcnow() + timedelta(hours=5, minutes=30)
    assert issue["reporting_date"] == india.date().isoformat()          # filled in, not taken from the form
    assert issue["reporting_time"][:2] == india.strftime("%H") or india.minute < 2
    assert issue["workflow_status"] == "open" and issue["raised_by_name"] == "Asha Dept"
    # only the org admin hears of it
    assert any(f"focus={issue['id']}" in n["link"] for n in _mine(client, "oa@x.com")["data"])
    for email in ("dm@x.com", "sa@x.com", "dept2@x.com"):
        assert not any(issue["id"] in (n["link"] or "") for n in _mine(client, email)["data"]), email
    # each department login sees only their own; the org admin sees them all
    assert [x["id"] for x in client.get("/api/dept-issues", headers=_as(client, "dept@x.com")).get_json()["data"]] == [issue["id"]]
    assert client.get("/api/dept-issues", headers=_as(client, "dept2@x.com")).get_json()["data"] == []
    assert client.get(f"/api/dept-issues/{issue['id']}", headers=_as(client, "dept2@x.com")).status_code in (403, 404)
    assert issue["id"] in {x["id"] for x in client.get("/api/dept-issues", headers=_as(client, "oa@x.com")).get_json()["data"]}
    assert client.get("/api/dept-issues", headers=_as(client, "dm@x.com")).status_code == 403
    # the department login can't change it once raised
    assert client.patch(f"/api/dept-issues/{issue['id']}", headers=_as(client, "dept@x.com"),
                        json={"details": "x"}).status_code == 403
    # only the org admin resolves it
    url = f"/api/workflow/dept-issues/{issue['id']}/transition"
    done = {"workflow_status": "resolved", "resolution_note": "Report sent by email"}
    for email in ("dm@x.com", "sa@x.com", "dept@x.com"):
        assert client.post(url, headers=_as(client, email), json=done).status_code == 403, email
    assert client.post(url, headers=_as(client, "oa@x.com"), json=done).status_code == 200
    # ... and the department login hears it's resolved
    told = [n for n in _mine(client, "dept@x.com")["data"] if n["title"] == "Your issue has been resolved"]
    assert len(told) == 1 and "/app/dept-issues" in told[0]["link"] and issue["id"] in told[0]["link"]
    oa_notice = next(n for n in _mine(client, "oa@x.com")["data"] if f"focus={issue['id']}" in n["link"])
    assert oa_notice["title"].startswith("Resolved")


def test_the_organisation_logo_reaches_the_browser_as_a_link(client, world):
    """The logo is a private file in storage: the header gets a signed link
    to it (never the bare path, which the browser can't open). A web address
    or an inline picture is passed on as it is."""
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    org = world["org"]
    for stored, wanted in (("data:image/svg+xml;utf8,<svg/>", "data:image/svg+xml;utf8,<svg/>"),
                           ("https://cdn.example.org/logo.png", "https://cdn.example.org/logo.png"),
                           ("uploads/abc/logo.png", None)):
        org.logo_url = stored
        db.session.commit()
        got = client.get("/api/meta/bootstrap", headers=_as(client, "oa@x.com")).get_json()["organisation"]["logo_src"]
        if wanted:
            assert got == wanted
        else:   # a stored file: a signed link (or nothing, where storage isn't set up) - never the bare path
            assert got != stored and (got is None or (got.startswith("http") and "logo.png" in got))


def test_a_school_loads_without_a_type_but_needs_its_map_point(client, world):
    """School type is optional for now (the seed data has none); the map point
    stays required. A Ramnagar Board school is accepted (a Samagra Shiksha
    one no longer is: only CBSE and Ramnagar Board are offered now)."""
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    place = {"district_id": str(world["school"].district_id), "location_lat": 29.5543, "location_lng": 79.7978}
    assert client.post("/api/schools", headers=_as(client, "oa@x.com"), json={
        **SCHOOL_CONTACT, **place, "name": "G.I.C. Old", "udise_code": "05090517901",
        "board": "Samagra Shiksha", "address": "G.I.C. Old, Almora"}).status_code == 400
    r = client.post("/api/schools", headers=_as(client, "oa@x.com"), json={
        **SCHOOL_CONTACT, **place, "name": "G.I.C. Test", "udise_code": "05090517902",
        "board": "RamNagar", "address": "G.I.C. Test, Almora"})
    assert r.status_code == 201, r.get_json()
    made = r.get_json()
    assert made["school_type"] is None and made["board"] == "RamNagar"
    # ... but not without its map point
    no_point = client.post("/api/schools", headers=_as(client, "oa@x.com"), json={
        **SCHOOL_CONTACT, "name": "G.I.C. Test 2", "udise_code": "05090517904",
        "district_id": str(world["school"].district_id), "board": "RamNagar", "address": "G.I.C. Test 2, Almora"})
    assert no_point.status_code == 400 and "Location" in no_point.get_json()["message"]
    # an unknown board is still refused
    bad = client.post("/api/schools", headers=_as(client, "oa@x.com"), json={
        **SCHOOL_CONTACT, "name": "X", "udise_code": "05090517903",
        "district_id": str(world["school"].district_id), "board": "SAMAGRA", "address": "X"})
    assert bad.status_code == 400


# ------------------------------------------------- soft delete (org admin)
def test_org_admin_soft_deletes_and_restores_what_they_add(client, world):
    """An org admin deletes Master Data records: they're only marked deleted
    (never removed), listed for them with is_deleted, and restorable. A record
    others still hang off can't be deleted; a deleted parent blocks a restore."""
    from app.models.masters import JobRole, Sector
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _as(client, "oa@x.com")

    # the school has a lab, a trainer and students under it
    r = client.delete(f"/api/schools/{world['school'].id}", headers=h)
    assert r.status_code == 400 and "still has labs, trainers, principals or students" in r.get_json()["message"]

    # a trainer: marked deleted, kept in the database, their login switched off
    tr = db.session.query(Trainer).filter_by(full_name="VT").one()
    tid = str(tr.id)
    assert client.delete(f"/api/trainers/{tid}", headers=h).status_code == 200
    db.session.expire_all()
    kept = db.session.get(Trainer, tid)
    assert kept is not None and kept.is_deleted is True and kept.status == "deleted"
    g_clear = client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"})
    assert g_clear.status_code == 403
    # gone from the ordinary list (and dropdowns), shown with ?deleted=all / only
    h = _as(client, "oa@x.com")
    ids = lambda q="": {row["id"]: row["is_deleted"] for row in client.get(f"/api/trainers{q}", headers=h).get_json()["data"]}  # noqa: E731
    assert tid not in ids()
    assert ids("?deleted=all")[tid] is True and list(ids("?deleted=only")) == [tid]
    boot = client.get("/api/meta/bootstrap", headers=h).get_json()
    assert tid not in {o["value"] for o in boot["options"]["trainers"]}
    assert boot["resources"]["trainers"]["can_delete"] is True
    # deleting twice: not found
    assert client.delete(f"/api/trainers/{tid}", headers=h).status_code == 404

    # restored: back in the list, and they can sign in again
    assert client.post(f"/api/trainers/{tid}/restore", headers=h).status_code == 200
    assert tid in ids()
    assert client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"}).status_code == 200

    # a job role under a sector: delete both, and the role waits for its sector
    h = _as(client, "oa@x.com")
    sec = Sector(organisation_id=world["org"].id, name="Drones")
    db.session.add(sec)
    db.session.flush()
    jr = JobRole(organisation_id=world["org"].id, name="Drone Pilot", sector_id=sec.id, class_band="9-10")
    db.session.add(jr)
    db.session.commit()
    assert client.delete(f"/api/sectors/{sec.id}", headers=h).status_code == 400      # the role is under it
    assert client.delete(f"/api/job-roles/{jr.id}", headers=h).status_code == 200
    assert client.delete(f"/api/sectors/{sec.id}", headers=h).status_code == 200
    r = client.post(f"/api/job-roles/{jr.id}/restore", headers=h)
    assert r.status_code == 400 and "Restore its sector 'Drones' first." in r.get_json()["message"]
    assert client.post(f"/api/sectors/{sec.id}/restore", headers=h).status_code == 200
    assert client.post(f"/api/job-roles/{jr.id}/restore", headers=h).status_code == 200


def test_only_the_org_admin_deletes_and_only_set_up_records(client, world):
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    dm = User(organisation_id=world["org"].id, full_name="DM", email="dm@x.com", role="DM")
    dm.set_password("Password@123")
    db.session.add(dm)
    db.session.commit()
    lab = str(world["lab"].id)
    for email in ("vt@x.com", "dm@x.com"):
        r = client.delete(f"/api/labs/{lab}", headers=_as(client, email))
        assert r.status_code == 403, email
        # ... nor do they see deleted rows, whatever they ask for
        listed = client.get("/api/labs?deleted=only", headers=_as(client, email))
        assert listed.status_code != 200 or listed.get_json()["data"] == [] or \
            all(not row["is_deleted"] for row in listed.get_json()["data"])
    # daily records aren't the org admin's to delete either
    sid = str(world["students"][0].id)
    assert client.delete(f"/api/students/{sid}", headers=_as(client, "oa@x.com")).status_code == 403


# ------------------------------------------- a student's own id
def test_a_students_id_is_given_and_never_changes(client, world):
    """The record's key (what everything about a student hangs off) is made by
    the server: not taken from a new record, not changed by an edit."""
    h = _login(client)
    wanted = "11111111-1111-1111-1111-111111111111"
    made = client.post("/api/students", headers=h, json={**_new_student(world), "id": wanted})
    assert made.status_code == 201, made.get_json()
    sid = made.get_json()["id"]
    assert sid != wanted
    r = client.patch(f"/api/students/{sid}", headers=h,
                     json={"id": "22222222-2222-2222-2222-222222222222", "first_name": "Renamed"})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["id"] == sid
    assert db.session.get(Student, sid).first_name == "Renamed"


# ------------------------------- org admin / district manager: search and figures
def _far_district(world):
    """A second district of the organisation: a school, a lab and a trainer."""
    first = db.session.get(District, world["school"].district_id)
    far = District(organisation_id=world["org"].id, state_id=first.state_id, name="Far District")
    db.session.add(far)
    db.session.flush()
    school = School(organisation_id=world["org"].id, district_id=far.id, name="Far School", udise_code="U2")
    db.session.add(school)
    db.session.flush()
    lab = Lab(organisation_id=world["org"].id, name="Far Lab", school_id=school.id,
              sector_id=world["lab"].sector_id, job_role_9_10_id=world["jr_low"].id)
    db.session.add(lab)
    db.session.flush()
    trainer = Trainer(organisation_id=world["org"].id, full_name="Far Trainer", school_id=school.id,
                      lab_id=lab.id, job_role_ids=str(world["jr_low"].id), phone="9876543210")
    db.session.add(trainer)
    db.session.commit()
    return {"district": far, "school": school, "lab": lab, "trainer": trainer}


def _admins(world):
    """An org admin, and a district manager of the first district only."""
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    dm = User(organisation_id=world["org"].id, full_name="DM", email="dm@x.com", role="DM")
    for u in (oa, dm):
        u.set_password("Password@123")
    dm.districts.append(db.session.get(District, world["school"].district_id))
    db.session.add_all([oa, dm])
    db.session.commit()


def test_district_manager_sees_only_their_districts_vt_issues(client, world):
    """A VT issue carries the trainer's lab, not a school: it is placed in a
    district through that lab (it used to show every district's)."""
    from app.models.operations import VTIssue
    far = _far_district(world)
    _admins(world)
    near = VTIssue(organisation_id=world["org"].id, lab_id=world["lab"].id, details="near", workflow_status="open")
    away = VTIssue(organisation_id=world["org"].id, lab_id=far["lab"].id, details="far", workflow_status="open")
    db.session.add_all([near, away])
    db.session.commit()
    near_id, away_id = str(near.id), str(away.id)
    h = _as(client, "dm@x.com")
    assert {r["id"] for r in client.get("/api/issues", headers=h).get_json()["data"]} == {near_id}
    assert client.get(f"/api/issues/{away_id}", headers=h).status_code in (403, 404)
    cards = {c["key"]: c["value"] for c in client.get("/api/dashboard/summary", headers=h).get_json()["cards"]}
    assert cards["pending_issues_action"] == 1
    # the org admin sees both
    h = _as(client, "oa@x.com")
    assert {r["id"] for r in client.get("/api/issues", headers=h).get_json()["data"]} == {near_id, away_id}


def test_lists_narrow_to_a_district_and_a_period(client, world):
    """?in_district= (all the schools of one district) and ?date_from= /
    ?date_to= (a dashboard number's period) on the lists."""
    from app.models.operations import VTIssue
    far = _far_district(world)
    _admins(world)
    db.session.add(Student(organisation_id=world["org"].id, school_id=far["school"].id, lab_id=far["lab"].id,
                           class_grade="9", section="A", first_name="Faraway"))
    db.session.add(VTIssue(organisation_id=world["org"].id, lab_id=far["lab"].id, details="far"))
    kids = world["students"]
    kids[0].date_of_enrolment, kids[1].date_of_enrolment = date(2026, 1, 10), date(2026, 3, 1)
    db.session.commit()
    h = _as(client, "oa@x.com")
    total = lambda url: client.get(url, headers=h).get_json()["pagination"]["total"]   # noqa: E731
    near_d, far_d = world["school"].district_id, far["district"].id
    assert total(f"/api/students?in_district={near_d}") == 3
    assert total(f"/api/students?in_district={far_d}") == 1
    assert total(f"/api/issues?in_district={far_d}") == 1           # placed through its lab
    assert total(f"/api/trainers?in_district={far_d}") == 1
    assert total("/api/students?in_district=not-a-district") == 0
    assert total("/api/students?date_from=2026-02-01") == 1
    assert total("/api/students?date_to=2026-02-01") == 1
    assert total("/api/students?date_from=2026-01-01&date_to=2026-12-31") == 2


def test_admin_search_finds_places_and_people_in_scope(client, world):
    far = _far_district(world)
    _admins(world)
    h = _as(client, "oa@x.com")
    found = client.get("/api/search?q=far", headers=h).get_json()["results"]
    assert {(r["kind"], r["label"]) for r in found} == {
        ("district", "Far District"), ("school", "Far School"), ("lab", "Far Lab"), ("trainer", "Far Trainer")}
    school = next(r for r in found if r["kind"] == "school")
    assert school["district_id"] == str(far["district"].id) and "U2" in school["detail"]
    trainer = next(r for r in found if r["kind"] == "trainer")
    assert trainer["school_id"] == str(far["school"].id) and trainer["district_id"] == str(far["district"].id)
    # by a trainer's mobile too
    assert [r["label"] for r in client.get("/api/search?q=98765432", headers=h).get_json()["results"]] == ["Far Trainer"]
    # too short to ask; a % typed in is looked for as it is, not a wildcard
    assert client.get("/api/search?q=f", headers=h).get_json()["results"] == []
    assert client.get("/api/search?q=%25%25", headers=h).get_json()["results"] == []
    # a district manager finds only what is in their district
    h = _as(client, "dm@x.com")
    assert client.get("/api/search?q=far", headers=h).get_json()["results"] == []
    assert ("school", "Sch") in {(r["kind"], r["label"]) for r in client.get("/api/search?q=sch", headers=h).get_json()["results"]}
    # for org admins and district managers only
    assert client.get("/api/search?q=far", headers=_as(client, "vt@x.com")).status_code == 403


def test_breakdown_and_silent_trainers(client, world):
    far = _far_district(world)
    _admins(world)
    near_trainer = db.session.query(Trainer).filter(Trainer.full_name == "VT").one()
    db.session.add(DailyAttendance(organisation_id=world["org"].id, trainer_id=near_trainer.id,
                                   school_id=world["school"].id, lab_id=world["lab"].id,
                                   date=date.today(), details="Punch In", punch="in"))
    db.session.commit()

    h = _as(client, "oa@x.com")
    d = client.get("/api/dashboard/breakdown", headers=h).get_json()
    assert d["level"] == "district" and d["district"] is None
    rows = {r["name"]: r for r in d["rows"]}
    assert rows["D"] == {**rows["D"], "schools": 1, "labs": 1, "trainers": 1, "students": 3, "pending": 3,
                         "marked": 1, "vt_issues": 0, "pr_issues": 0}
    assert rows["Far District"] == {**rows["Far District"], "schools": 1, "trainers": 1, "students": 0, "marked": 0}
    assert d["totals"]["trainers"] == 2 and d["totals"]["marked"] == 1
    # one district opened: its schools, and the way back
    far_id = str(far["district"].id)
    one = client.get(f"/api/dashboard/breakdown?district_id={far_id}", headers=h).get_json()
    assert one["level"] == "school" and one["can_go_back"] and [r["name"] for r in one["rows"]] == ["Far School"]
    # the trainer who hasn't marked attendance - never, here
    silent = client.get("/api/dashboard/silent-trainers", headers=h).get_json()
    assert silent["total"] == 1 and silent["rows"][0]["name"] == "Far Trainer"
    assert silent["rows"][0]["last_marked"] is None and silent["rows"][0]["district_id"] == far_id
    # an exited trainer is no longer counted or chased
    far["trainer"].trainer_status = "exited"
    db.session.commit()
    assert client.get("/api/dashboard/silent-trainers", headers=h).get_json()["total"] == 0
    assert client.get(f"/api/dashboard/breakdown?district_id={far_id}", headers=h).get_json()["rows"][0]["trainers"] == 0

    # a district manager with one district goes straight to its schools
    h = _as(client, "dm@x.com")
    mine = client.get("/api/dashboard/breakdown", headers=h).get_json()
    assert mine["level"] == "school" and not mine["can_go_back"] and [r["name"] for r in mine["rows"]] == ["Sch"]
    assert client.get(f"/api/dashboard/breakdown?district_id={far_id}", headers=h).status_code == 404
    assert client.get("/api/dashboard/silent-trainers", headers=h).get_json()["total"] == 0
    # for org admins and district managers only
    assert client.get("/api/dashboard/breakdown", headers=_as(client, "vt@x.com")).status_code == 403


def test_a_trainer_who_leaves_is_signed_out_at_once(client, world):
    """Deleting a trainer, or marking them exited, switches their login off -
    and a session already open ends with its next request: neither its access
    token nor its 14-day refresh token works any more. Back at work (active
    again, or restored), they can sign in again."""
    from flask import g
    _admins(world)
    vt = db.session.query(User).filter(User.email == "vt@x.com").one()
    tid = str(db.session.query(Trainer).filter(Trainer.user_id == vt.id).one().id)

    def session():
        g.pop("current_user", None)
        r = client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"})
        if r.status_code != 200:
            return r.status_code
        body = r.get_json()
        return ({"Authorization": f"Bearer {body['access_token']}"},
                {"Authorization": f"Bearer {body['refresh_token']}"})

    def works(tokens):
        access, refresh = tokens
        g.pop("current_user", None)
        a = client.get("/api/auth/me", headers=access).status_code
        g.pop("current_user", None)
        return a, client.post("/api/auth/refresh", headers=refresh).status_code

    def as_admin(method, path, **kw):
        r = getattr(client, method)(path, headers=_as(client, "oa@x.com"), **kw)
        assert r.status_code == 200, r.get_json()

    open_session = session()
    assert works(open_session) == (200, 200)
    # marked exited: the open session ends, and they can't sign in again
    as_admin("patch", f"/api/trainers/{tid}", json={"trainer_status": "exited"})
    assert works(open_session) == (401, 401)
    assert session() == 403
    # back at work: they can
    as_admin("patch", f"/api/trainers/{tid}", json={"trainer_status": "active"})
    open_session = session()
    assert works(open_session) == (200, 200)
    # a login switched off by hand stays off through other edits of the trainer
    db.session.get(User, vt.id).status = "disabled"
    db.session.commit()
    as_admin("patch", f"/api/trainers/{tid}", json={"qualification": "B.Voc"})
    assert db.session.get(User, vt.id).status == "disabled"
    db.session.get(User, vt.id).status = "active"
    db.session.commit()
    # deleted: the open session ends too; restored, they're back
    as_admin("delete", f"/api/trainers/{tid}")
    assert works(open_session) == (401, 401)
    as_admin("post", f"/api/trainers/{tid}/restore")
    assert works(session()) == (200, 200)
    # an exited trainer, deleted and restored, is still exited - and still off
    as_admin("patch", f"/api/trainers/{tid}", json={"trainer_status": "exited"})
    as_admin("delete", f"/api/trainers/{tid}")
    as_admin("post", f"/api/trainers/{tid}/restore")
    assert session() == 403


def test_a_replacement_trainer_carries_on_with_the_labs_mapps(client, world):
    """A MAPP belongs to the class: the trainer who takes over a lab sees the
    MAPPs filed for it by those who taught there before - deleted, exited or
    moved to another lab - but never a colleague's who is still in the lab."""
    from app.models.operations import MonthlyAttendanceReport as MAPP
    far = _far_district(world)
    org, school, lab = world["org"].id, world["school"].id, world["lab"].id
    me = db.session.query(Trainer).join(User, User.id == Trainer.user_id).filter(User.email == "vt@x.com").one()
    colleague_login = User(organisation_id=org, full_name="VT Two", email="vt2@x.com", role="VT", school_id=school)
    colleague_login.set_password("Password@123")
    db.session.add(colleague_login)
    db.session.flush()
    colleague_login.labs.append(world["lab"])
    colleague = Trainer(organisation_id=org, full_name="VT Two", school_id=school, lab_id=lab,
                        job_role_ids=str(world["jr_high"].id), user_id=colleague_login.id)
    deleted = Trainer(organisation_id=org, full_name="Gone", school_id=school, lab_id=lab, is_deleted=True)
    exited = Trainer(organisation_id=org, full_name="Exited", school_id=school, lab_id=lab, trainer_status="exited")
    moved = Trainer(organisation_id=org, full_name="Moved", school_id=far["school"].id, lab_id=far["lab"].id)
    db.session.add_all([colleague, deleted, exited, moved])
    db.session.flush()

    def mapp(trainer, lab_id):
        m = MAPP(organisation_id=org, school_id=school, lab_id=lab_id, trainer_id=trainer.id,
                 academic_year="2025-26", month=5, document_url="uploads/x/m.pdf")
        db.session.add(m)
        db.session.flush()
        return str(m.id)
    mine, theirs = mapp(me, lab), mapp(colleague, lab)
    before_me = {mapp(deleted, lab), mapp(exited, lab), mapp(moved, lab)}     # moved has left this lab
    elsewhere = mapp(far["trainer"], far["lab"].id)
    db.session.commit()

    seen = lambda email: {r["id"] for r in client.get("/api/mapp", headers=_as(client, email)).get_json()["data"]}
    assert seen("vt@x.com") == {mine} | before_me
    assert seen("vt2@x.com") == {theirs} | before_me
    h = _as(client, "vt@x.com")
    one = client.get(f"/api/mapp/{next(iter(before_me))}", headers=h)
    assert one.status_code == 200 and one.get_json()["uploaded_by"] in {"Gone", "Exited", "Moved"}
    assert client.get(f"/api/mapp/{theirs}", headers=h).status_code in (403, 404)
    assert client.get(f"/api/mapp/{elsewhere}", headers=h).status_code in (403, 404)


def _run_migration(filename):
    """Run one migration's upgrade() on the test database, as a deploy would."""
    import importlib.util
    import pathlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = pathlib.Path(__file__).resolve().parent.parent / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(path.stem, path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(db.session.connection())):
        migration.upgrade()
    db.session.commit()
    db.session.expire_all()


def test_students_without_an_admission_number_are_given_one(app, world):
    """Migration 0028 numbers the students added without one, school by school,
    as the app numbers new ones; numbers already there are kept and stepped
    over; running it again changes nothing."""
    from datetime import datetime

    far = _far_district(world)
    added = iter(range(1, 60))

    def kid(name, school, **kw):
        s = Student(organisation_id=world["org"].id, school_id=school.id, class_grade="9", first_name=name,
                    created_at=datetime(2026, 6, 1, 10, 0, next(added)), **kw)
        db.session.add(s)
        return s
    typed = kid("Typed", world["school"], academic_year="2026-27", admission_number="ADM/77")
    numbered = kid("Numbered", world["school"], academic_year="2026-27", admission_number="20260002")
    first = kid("First", world["school"], academic_year="2026-27")
    blank = kid("Blank", world["school"], academic_year="2026-27", admission_number="  ")
    gone = kid("Gone", world["school"], academic_year="2026-27", is_deleted=True)
    last_year = kid("LastYear", world["school"], academic_year="2025-26")
    away = kid("Away", far["school"], academic_year="2026-27")
    db.session.commit()

    def run():
        _run_migration("0028_admission_numbers.py")
        return {s.id: s.admission_number for s in db.session.query(Student)}

    numbers = run()
    assert (numbers[typed.id], numbers[numbered.id]) == ("ADM/77", "20260002")       # kept as they were
    assert [numbers[s.id] for s in (first, blank, gone)] == ["20260003", "20260004", "20260005"]
    assert numbers[last_year.id] == "20250001" and numbers[away.id] == "20260001"    # per year, per school
    assert all(numbers.values())                                                       # nobody left without one
    in_school = [n for sid, n in numbers.items() if db.session.get(Student, sid).school_id == world["school"].id]
    assert len(in_school) == len(set(in_school))                                       # never given twice
    assert run() == numbers                                                            # again: nothing changes


def test_trainers_already_exited_are_signed_out_by_the_release(app, world):
    """Migration 0029 switches off the logins of trainers already marked exited
    - unless the same login is still at work on another trainer record."""
    def login(email, *records):
        u = User(organisation_id=world["org"].id, full_name=email, email=email, role="VT")
        u.set_password("Password@123")
        db.session.add(u)
        db.session.flush()
        for status in records:
            db.session.add(Trainer(organisation_id=world["org"].id, full_name=email, school_id=world["school"].id,
                                   lab_id=world["lab"].id, trainer_status=status, user_id=u.id))
        return u
    left = login("left@x.com", "exited")
    moved = login("moved@x.com", "exited", "active")     # exited from one record, working on another
    working = login("working@x.com", "active")
    db.session.commit()
    _run_migration("0029_exited_trainers_signed_out.py")
    assert [db.session.get(User, u.id).status for u in (left, moved, working)] == ["disabled", "active", "active"]


def test_an_org_admin_sends_a_vt_a_remark(client, world):
    """The Remark button on the Trainers list: an org admin writes a remark on
    a VT's performance, dated and timed as it is sent (whatever the form
    says); the VT gets it, in full, as a notification that opens as a popup.
    Only an org admin sends one, to a VT who can read it; once sent it isn't
    changed or deleted."""
    from app.models.misc import Notification
    from app.models.operations import TrainerRemark
    _admins(world)
    vt = db.session.query(User).filter(User.email == "vt@x.com").one()
    trainer = db.session.query(Trainer).filter(Trainer.user_id == vt.id).one()
    tid = str(trainer.id)
    oa = _as(client, "oa@x.com")
    text = "Good work with the Class 9 practicals.\nPlease keep the lab register up to date."

    r = client.post("/api/trainer-remarks", headers=oa,
                    json={"trainer_id": tid, "remark": f"  {text}  ", "remark_date": "2020-01-01", "remark_time": "03:00"})
    assert r.status_code == 201, r.get_json()
    saved = db.session.get(TrainerRemark, r.get_json()["id"])
    assert saved.remark == text and saved.remark_date != date(2020, 1, 1)          # stamped as sent
    assert abs(saved.remark_date - date.today()) <= timedelta(days=1)

    notice = db.session.query(Notification).filter(Notification.user_id == vt.id, Notification.category == "remark").one()
    assert (notice.title, notice.body, notice.is_read) == ("Remark from OA", text, False)
    mine = client.get("/api/me/notifications", headers=_as(client, "vt@x.com")).get_json()["data"]
    assert [n["body"] for n in mine if n["category"] == "remark"] == [text]

    # nothing to send, or too much
    for bad, why in (("   ", "Write the remark"), ("x" * 2001, "2,000")):
        r = client.post("/api/trainer-remarks", headers=_as(client, "oa@x.com"), json={"trainer_id": tid, "remark": bad})
        assert r.status_code == 400 and why in r.get_json()["message"]
    # an org admin's alone - and as sent
    rid = str(saved.id)
    for email in ("dm@x.com", "vt@x.com"):
        assert client.post("/api/trainer-remarks", headers=_as(client, email),
                           json={"trainer_id": tid, "remark": "Hi"}).status_code == 403
    oa = _as(client, "oa@x.com")
    assert client.patch(f"/api/trainer-remarks/{rid}", headers=oa, json={"remark": "Changed"}).status_code == 403
    assert client.delete(f"/api/trainer-remarks/{rid}", headers=oa).status_code == 403
    assert client.get("/api/trainer-remarks", headers=_as(client, "vt@x.com")).status_code == 403
    # only to a VT who can read it: not one who has left, nor one with no login
    trainer.trainer_status = "exited"
    db.session.commit()
    r = client.post("/api/trainer-remarks", headers=_as(client, "oa@x.com"), json={"trainer_id": tid, "remark": "Hi"})
    assert r.status_code == 400 and "left" in r.get_json()["message"]
    no_login = Trainer(organisation_id=world["org"].id, full_name="No Login", school_id=world["school"].id,
                       lab_id=world["lab"].id)
    db.session.add(no_login)
    db.session.commit()
    r = client.post("/api/trainer-remarks", headers=_as(client, "oa@x.com"),
                    json={"trainer_id": str(no_login.id), "remark": "Hi"})
    assert r.status_code == 400 and "login" in r.get_json()["message"]


def test_every_list_shows_everything_and_searches_by_its_places_and_people(client, world):
    """A list opens with everything the user may see - no district or school
    to pick first - and its search box takes any words: each must be found in
    the record itself or in the name of its school (or UDISE code), district,
    VT or student. The search only ever narrows what the user may see."""
    from app.models.operations import FieldVisit, VTIssue
    far = _far_district(world)
    _admins(world)
    org = world["org"].id
    near = FieldVisit(organisation_id=org, school_id=world["school"].id, lab_id=world["lab"].id,
                      organisation_name="Tata Motors", purpose="Assembly line")
    away = FieldVisit(organisation_id=org, school_id=far["school"].id, lab_id=far["lab"].id,
                      organisation_name="Bajaj Auto", purpose="Paint shop")
    db.session.add_all([near, away, VTIssue(organisation_id=org, lab_id=far["lab"].id, details="Projector broken",
                                            workflow_status="open")])
    db.session.commit()
    near_id, away_id = str(near.id), str(away.id)

    oa = _as(client, "oa@x.com")
    found = lambda url, term="": {r["id"] for r in client.get(   # noqa: E731
        f"{url}?search={term}", headers=oa).get_json()["data"]}
    assert found("/api/field-visits") == {near_id, away_id}            # no pick needed
    assert found("/api/field-visits", "tata") == {near_id}             # its own field
    assert found("/api/field-visits", "far school") == {away_id}       # its school, every word
    assert found("/api/field-visits", "U2") == {away_id}               # the school's UDISE code
    assert found("/api/field-visits", "far%20district") == {away_id}   # its district
    assert found("/api/field-visits", "far trainer") == {away_id}      # the VT teaching in its lab
    assert found("/api/field-visits", "  PAINT   bajaj ") == {away_id}  # any case, any spacing
    assert found("/api/field-visits", "tata far") == set()              # every word must match
    assert found("/api/field-visits", "%25") == set()                   # % is a character, not a wildcard
    assert found("/api/students", "stu1") == {str(world["students"][1].id)}
    assert len(found("/api/students", "sch")) == 3                      # the students of "Sch"
    assert found("/api/students", "far") == set()
    assert len(found("/api/issues", "far trainer projector")) == 1
    # a trainer is found by their own name and school, not a colleague's
    assert {r["full_name"] for r in client.get("/api/trainers?search=far", headers=oa).get_json()["data"]} == {"Far Trainer"}

    # a district manager of the first district searches only that district
    dm = _as(client, "dm@x.com")
    assert {r["id"] for r in client.get("/api/field-visits?search=bajaj", headers=dm).get_json()["data"]} == set()
    assert {r["id"] for r in client.get("/api/field-visits", headers=dm).get_json()["data"]} == {near_id}

    # the box says what it searches
    boot = client.get("/api/meta/bootstrap", headers=oa).get_json()["resources"]
    assert boot["field-visits"]["search_by"] == ["organisation", "address", "purpose", "school", "district", "VT"]
    assert boot["attendance"]["search_by"][-3:] == ["school", "district", "VT"]


# --------------------------------------------- one's own password (My Profile)
def test_anyone_signed_in_sets_their_own_password_without_the_old_one(client, world):
    """My Profile -> Reset password asks for the new password twice, not the
    old one: being signed in is the proof. The server still wants a strong one."""
    h = _as(client, "vt@x.com")
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    vt.must_change_password = True
    db.session.commit()
    assert client.post("/api/auth/change-password", headers=h, json={"new_password": "short"}).status_code == 400
    r = client.post("/api/auth/change-password", headers=h, json={"new_password": "Fresh1234"})
    assert r.status_code == 200, r.get_json()
    assert db.session.get(User, vt.id).must_change_password is False
    assert client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Fresh1234"}).status_code == 200
    # ... and nobody signed out can
    from flask import g
    g.pop("current_user", None)
    assert client.post("/api/auth/change-password", json={"new_password": "Other1234"}).status_code == 401


# ------------------------------------------- a trainer's nature of appointment
def test_a_trainer_is_outsourced_and_old_contractual_rows_stay(client, world):
    """A trainer's appointment is Outsource, no longer Contractual; a row that
    already says Contractual keeps it. A principal's list is as it was."""
    h = _as(client, "vt@x.com")
    enums = client.get("/api/meta/bootstrap", headers=h).get_json()["enums"]
    assert [o["value"] for o in enums["trainer_appointment_nature"]] == ["Outsource", "Adhoc", "Regular", "Guest"]
    assert "Contractual" in [o["value"] for o in enums["appointment_nature"]]
    row = {"school_name": "GIC Old", "date_of_joining": "2019-07-01", "date_of_relieving": "2021-03-31"}
    for nature, code in (("Outsource", 200), ("Contractual", 200), ("Permanent", 400)):
        r = client.patch("/api/profile", headers=h, json={"postings": [{**row, "appointment_nature": nature}]})
        assert r.status_code == code, (nature, r.get_json())
    # the trainer's own record: added as Outsource, not Contractual; one that
    # already says Contractual keeps it through other edits
    oa = User(organisation_id=world["org"].id, full_name="OA", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    h = _as(client, "oa@x.com")
    body = _trainer_body(world, job_role_ids=str(world["jr_high"].id))
    assert client.post("/api/trainers", headers=h, json={**body, "appointment_nature": "Contractual"}).status_code == 400
    r = client.post("/api/trainers", headers=h, json={**body, "appointment_nature": "Outsource"})
    assert r.status_code == 201, r.get_json()
    tid = r.get_json()["id"]
    db.session.get(Trainer, tid).appointment_nature = "Contractual"
    db.session.commit()
    r = client.patch(f"/api/trainers/{tid}", headers=h, json={"appointment_nature": "Contractual", "phone": "9876500002"})
    assert r.status_code == 200 and r.get_json()["appointment_nature"] == "Contractual", r.get_json()
