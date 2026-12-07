"""`flask import-seed`: the clean seed workbook into one organisation."""
import glob
import os

import openpyxl
import pytest

from app import create_app
from app.config import TestConfig
from app.extensions import db
from tests.conftest import reset_schema
from app.models.organisation import Organisation
from app.models.user import User
from app.models.geography import School
from app.models.lab import Lab, Trainer
from app.models.misc import AuditLog
from app.models.misc import Notification

SHEETS = {
    "1 State": (["State name *", "Code *"], [["Uttarakhand", "UK"]]),
    "2 Districts": (["District name *", "Code", "State *"], [["Almora", "UK-01", "Uttarakhand"]]),
    "3 Sectors": (["Sector name *"], [["IT/ITeS"], ["Electronics & Hardware"]]),
    "4 Job Roles": (["Job role name *", "Sector *", "Class band *", "QP code", "NSQF level", "Used by labs"], [
        ["Domestic Data Entry Operator", "IT/ITeS", "9-10", None, None, 1],
        ["Junior Software Developer", "IT/ITeS", "11-12", None, None, 1],
        ["Drone Service Technician", "Electronics & Hardware", "11-12", None, None, 1]]),
    "5 Academic Years": (["Label *", "Start date *", "End date *", "Current", "Notes"],
                         [["2026-27", "01/04/2026", "31/03/2027", "Yes", None]]),
    "6 Schools": (["School name *", "UDISE code *", "District *", "Block", "School type", "Board of school *",
                   "Full address *", "Email *", "Phone *", "Latitude *", "Longitude *", "Source row", "Notes"], [
        ["GIC One", "05090517902", "Almora", "B1", None, "Samagra Shiksha", "GIC One, Almora", "one@x.com",
         "9410715734", 29.55, 79.79, 2, None],
        ["GIC Two", "05090517903", "Almora", "B1", None, "PM Shri", "GIC Two, Almora",
         "pending.05090517903@placeholder.invalid", "9999999999", 29.56, 79.80, 3, None]]),
    "7 Labs": (["Lab name *", "School UDISE code *", "School name", "Trade / Sector *", "Job role (Class 9-10)",
                "Job role (Class 11-12)", "AY of setup *", "Source row (VT sheet)"], [
        ["IT/ITeS Lab", "05090517902", "GIC One", "IT/ITeS", "Domestic Data Entry Operator",
         "Junior Software Developer", "2026-27", 2],
        ["Electronics & Hardware Lab", "05090517903", "GIC Two", "Electronics & Hardware", None,
         "Drone Service Technician", "2026-27", 3]]),
    "8 Trainers": (["Full name *", "Gender *", "Email *", "Mobile *", "School UDISE code *", "School name", "Lab *",
                    "Job role(s) taught *", "Date of joining (DD/MM/YYYY) *", "VTP (training provider)",
                    "Candidate's code", "Source row (VT sheet)", "Notes"], [
        ["Asha Rawat", "Female", "Asha.Rawat@x.com", "9876500001", "05090517902", "GIC One", "IT/ITeS Lab",
         "Domestic Data Entry Operator; Junior Software Developer", "28/10/2026", "-", "VT1", 2, None],
        ["Ravi Negi", "Male", "ravi.negi@x.com", "9876500002", "05090517903", "GIC Two", "Electronics & Hardware Lab",
         "Drone Service Technician", "28/10/2026", "-", "VT2", 3, None]]),
}


def _workbook(folder, change=None):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, (head, rows) in SHEETS.items():
        ws = wb.create_sheet(title)
        ws.append(head)
        for r in rows:
            ws.append(list(r))
    if change:
        change(wb)
    path = os.path.join(folder, "clean.xlsx")
    wb.save(path)
    return path


@pytest.fixture
def app():
    app = create_app(TestConfig)
    with app.app_context():
        reset_schema()
        yield app
        db.session.remove()


@pytest.fixture
def org_admin(app):
    org = Organisation(name="Rural Nurture and Advancement Foundation", org_code="RNAF")
    db.session.add(org)
    db.session.flush()
    oa = User(organisation_id=org.id, full_name="OA", email="oa@x.com", role="OA")
    sa = User(full_name="SA", email="sa@x.com", role="SA")     # would hear of each login an org admin makes
    for u in (oa, sa):
        u.set_password("Password@123")
    db.session.add_all([oa, sa])
    db.session.commit()
    return oa


def _run(app, path, *extra):
    return app.test_cli_runner().invoke(args=["import-seed", path, "--org", "rnaf", "--by", "oa@x.com", *extra])


def test_a_dry_run_checks_everything_and_keeps_nothing(app, org_admin, tmp_path):
    r = _run(app, _workbook(str(tmp_path)))
    assert r.exit_code == 0, r.output
    assert "Dry run" in r.output and "No problems" in r.output
    assert db.session.query(School).count() == 0 and db.session.query(Trainer).count() == 0
    assert not glob.glob(str(tmp_path / "Abhiyudhya Logins*"))


def test_the_load_makes_every_record_and_the_trainers_logins(app, org_admin, tmp_path):
    path = _workbook(str(tmp_path))
    r = _run(app, path, "--commit")
    assert r.exit_code == 0, r.output
    school = db.session.query(School).filter_by(udise_code="05090517902").one()
    assert school.board == "Samagra Shiksha" and school.location is not None
    drone = db.session.query(Lab).filter_by(name="Electronics & Hardware Lab").one()
    assert drone.job_role_9_10_id is None and drone.sections_9 == "A"
    asha = db.session.query(Trainer).filter_by(email="asha.rawat@x.com").one()
    assert len(asha.job_role_id_list) == 2 and asha.vtp_name == "RNAF"
    # nobody is told about each row - not even the super admin about each login
    assert db.session.query(Notification).count() == 0
    assert db.session.query(AuditLog).filter_by(entity="trainer").count() == 2

    # the logins file: written only now, and its passwords work (once)
    files = glob.glob(str(tmp_path / "Abhiyudhya Logins - *.xlsx"))
    assert len(files) == 1 and not glob.glob(str(tmp_path / "*.partial"))
    rows = list(openpyxl.load_workbook(files[0])["VT Logins"].iter_rows(values_only=True))
    assert len(rows) == 3
    head = rows[0]
    first = dict(zip(head, rows[1]))
    client = app.test_client()
    signed = client.post("/api/auth/login", json={"email": first["Username (email)"], "password": first["One-time password"]})
    assert signed.status_code == 200 and signed.get_json()["user"]["must_change_password"] is True
    user = db.session.query(User).filter_by(email="asha.rawat@x.com").one()
    assert [l.name for l in user.labs] == ["IT/ITeS Lab"] and user.role == "VT"

    # a second run finds it all there, adds nothing and makes no new logins
    again = _run(app, path, "--commit")
    assert again.exit_code == 0, again.output
    assert "No new logins" in again.output
    assert db.session.query(School).count() == 2 and db.session.query(User).filter_by(role="VT").count() == 2


def test_one_problem_and_nothing_is_saved(app, org_admin, tmp_path):
    def spoil(wb):
        wb["6 Schools"]["F3"] = "Some Board"                   # GIC Two's board
        wb["8 Trainers"]["H2"] = "Plumber (General)"           # not a role of Asha's lab
    r = _run(app, _workbook(str(tmp_path), spoil), "--commit")
    assert r.exit_code == 1
    assert "6 Schools, row 3: Pick the school's board from the list." in r.output
    assert "8 Trainers, row 2: 'Plumber (General)' isn't a job role of IT/ITeS Lab at GIC One." in r.output
    assert "nothing was saved" in r.output
    assert db.session.query(School).count() == 0 and db.session.query(User).filter_by(role="VT").count() == 0
    assert not glob.glob(str(tmp_path / "Abhiyudhya Logins*"))


def test_only_this_organisations_admin_may_load_it(app, org_admin, tmp_path):
    other = Organisation(name="Other", org_code="OTHER")
    db.session.add(other)
    db.session.flush()
    stranger = User(organisation_id=other.id, full_name="Other OA", email="other@x.com", role="OA")
    stranger.set_password("Password@123")
    db.session.add(stranger)
    db.session.commit()
    r = app.test_cli_runner().invoke(args=["import-seed", _workbook(str(tmp_path)), "--org", "RNAF", "--by", "other@x.com"])
    assert r.exit_code != 0 and "must be this organisation's Org Admin" in r.output


def test_two_districts_of_one_name_stop_the_load(app, org_admin, tmp_path):
    # an older, misspelt state already holds an 'ALMORA': the sheet's 'Almora' could be either
    from app.models.geography import State, District
    old = State(organisation_id=org_admin.organisation_id, name="UTTRAKHAND")
    db.session.add(old)
    db.session.flush()
    db.session.add(District(organisation_id=org_admin.organisation_id, state_id=old.id, name="ALMORA"))
    db.session.commit()
    r = _run(app, _workbook(str(tmp_path)), "--commit")
    assert r.exit_code == 1
    assert "6 Schools, row 2: There are 2 districts called 'Almora' (in different states)" in r.output
    assert db.session.query(School).count() == 0


# ------------------------------------------------------------------ --replace
def _replacement(folder):
    """The next workbook: GIC One again (renamed, a new board), GIC Three new,
    GIC Two gone; Asha stays where she is (no school or lab given), Ravi has
    left, Meena is new; a principal and a district manager."""
    def change(wb):
        ws = wb["6 Schools"]
        ws.delete_rows(2, ws.max_row)
        ws.append(["GIC One Inter College", "05090517902", "Almora", "B2", "Co-education", "UK Board",
                   "GIC One, B2, Almora", "one@x.com", "9410715734", 29.55, 79.79, 2, None])
        ws.append(["GIC Three", "05090517904", "Almora", "B1", "Girls", "CBSE", "GIC Three, B1, Almora",
                   "three@x.com", "9410715799", 29.57, 79.81, 3, None])
        ws = wb["7 Labs"]
        ws.delete_rows(2, ws.max_row)
        ws.append(["IT/ITeS Lab", "05090517902", "GIC One", "IT/ITeS", "Domestic Data Entry Operator",
                   "Junior Software Developer", "2026-27", 2])
        ws.append(["Electronics & Hardware Lab", "05090517904", "GIC Three", "Electronics & Hardware", None,
                   "Drone Service Technician", "2026-27", 3])
        ws = wb["8 Trainers"]
        ws.delete_rows(2, ws.max_row)
        ws.append(["Asha Rawat", "Female", "asha.rawat@x.com", "9876500001", None, None, None, None, None, "-", "VT1", 2, None])
        ws.append(["Meena Bisht", "Female", "meena@x.com", "9876500003", "05090517904", "GIC Three",
                   "Electronics & Hardware Lab", "Drone Service Technician", "01/12/2026", "-", "VT3", 3, None])
        # no school known: loads only if the portal already has them (it hasn't)
        ws["N1"] = "If not in the portal"
        ws.append(["Nobody Known", "Male", "nobody@x.com", "9876500009", None, None, None, None, None, "-", "VT9", 4,
                   None, "Hold back"])
        ws = wb.create_sheet("9 Principals")
        ws.append(["Full name *", "Gender *", "Mobile *", "Email *", "School UDISE code *", "School name"])
        ws.append(["Praveen Tewari", "Male", "9411328989", "one@x.com", "05090517902", "GIC One"])
        ws = wb.create_sheet("10 District Managers")
        ws.append(["Full name *", "Email *", "Mobile *", "Districts *"])
        ws.append(["Pankaj Kothari", "Pankaj.Kothari@x.com", "8410397032", "Almora"])
    path = _workbook(folder, change)
    os.rename(path, os.path.join(folder, "replace.xlsx"))
    return os.path.join(folder, "replace.xlsx")


def _rows_per_table():
    return {t.name: db.session.execute(db.select(db.func.count()).select_from(t)).scalar()
            for t in db.metadata.sorted_tables}


def test_replace_hides_everything_then_loads_the_workbook_as_all_there_is(app, org_admin, tmp_path):
    """--replace: the old records are hidden (marked deleted, status
    'replaced'), never removed; the workbook is then all the organisation
    has. A school comes back by its UDISE code; a person's login comes back
    with the same password; a trainer with no school and lab stays where they
    were; the org admin and the department logins aren't touched."""
    from app.models.geography import Principal
    from app.models.student import Student
    first = str(tmp_path / "first")
    os.makedirs(first)
    assert _run(app, _workbook(first), "--commit").exit_code == 0
    org_id = org_admin.organisation_id
    one = db.session.query(School).filter_by(udise_code="05090517902").one()
    old_lab = db.session.query(Lab).filter_by(school_id=one.id).one()
    asha = db.session.query(User).filter_by(email="asha.rawat@x.com").one()
    asha.set_password("Mine@12345")                  # she has set her own
    dept = User(organisation_id=org_id, full_name="Dept", email="dept@x.com", role="DEPT")
    dept.set_password("Password@123")
    db.session.add_all([dept, Student(organisation_id=org_id, school_id=one.id, lab_id=old_lab.id,
                                      job_role_id=old_lab.job_role_9_10_id, class_grade="9", section="A",
                                      roll_number="1", first_name="Kid")])
    db.session.commit()
    one_id, asha_id = one.id, asha.id
    before = _rows_per_table()

    second = str(tmp_path / "second")
    os.makedirs(second)
    path = _replacement(second)
    dry = _run(app, path, "--replace")
    assert dry.exit_code == 0, dry.output
    assert "hidden" in dry.output and "No problems" in dry.output
    assert _rows_per_table() == before and db.session.query(School).filter_by(is_deleted=True).count() == 0

    r = _run(app, path, "--replace", "--commit")
    assert r.exit_code == 0, r.output
    assert "Logins switched back on (same email, same password): 1 trainers" in r.output
    assert "1 held back (not in the portal)" in r.output
    assert db.session.query(Trainer).filter_by(email="nobody@x.com").count() == 0
    db.session.expire_all()
    # nothing removed - every table has as many rows or more
    after = _rows_per_table()
    assert all(after[t] >= n for t, n in before.items())

    # GIC One: the same school, the workbook's details; GIC Two hidden
    one = db.session.get(School, one_id)
    assert (one.is_deleted, one.name, one.board, one.school_type) == (False, "GIC One Inter College", "UK Board", "Co-education")
    two = db.session.query(School).filter_by(udise_code="05090517903").one()
    assert (two.is_deleted, two.status) == (True, "replaced")
    live = lambda model: db.session.query(model).filter_by(is_deleted=False)   # noqa: E731
    assert {s.udise_code for s in live(School)} == {"05090517902", "05090517904"}
    assert live(Student).count() == 0 and db.session.query(Student).count() == 1
    new_lab = live(Lab).filter_by(school_id=one_id).one()
    assert new_lab.id != old_lab.id and db.session.get(Lab, old_lab.id).is_deleted

    # Asha: a new record on GIC One's new IT lab, teaching what she taught, her login and password as they were
    asha_now = live(Trainer).filter_by(email="asha.rawat@x.com").one()
    assert (asha_now.lab_id, asha_now.user_id, len(asha_now.job_role_id_list)) == (new_lab.id, asha_id, 2)
    assert [lab.id for lab in db.session.get(User, asha_id).labs] == [new_lab.id]
    client = app.test_client()
    signed = lambda email, pw: client.post("/api/auth/login", json={"email": email, "password": pw}).status_code  # noqa: E731
    assert signed("asha.rawat@x.com", "Mine@12345") == 200
    # Ravi has left: hidden, can't sign in; the org admin and the department login carry on
    ravi = db.session.query(User).filter_by(email="ravi.negi@x.com").one()
    assert (ravi.is_deleted, ravi.status) == (True, "replaced") and signed("ravi.negi@x.com", "Password@123") == 401
    assert signed("oa@x.com", "Password@123") == 200 and signed("dept@x.com", "Password@123") == 200

    # the new people's logins, a sheet each
    pr = live(Principal).one()
    assert pr.linked_school_id == one_id and one.principal_id == pr.id
    dm = db.session.query(User).filter_by(email="pankaj.kothari@x.com").one()
    assert dm.role == "DM" and [d.name for d in dm.districts] == ["Almora"]
    book = openpyxl.load_workbook(glob.glob(os.path.join(second, "Abhiyudhya Logins - *.xlsx"))[0])
    assert book.sheetnames == ["Read me", "VT Logins", "Principal Logins", "District Manager Logins"]
    assert [r[1] for r in book["VT Logins"].iter_rows(min_row=2, values_only=True)] == ["Meena Bisht"]

    # loading the same workbook again the same way finds it all, and changes nothing that matters
    again = _run(app, path, "--replace")
    assert again.exit_code == 0, again.output
    assert "No problems" in again.output


def test_a_problem_in_a_replacement_hides_nothing(app, org_admin, tmp_path):
    first = str(tmp_path / "first")
    os.makedirs(first)
    assert _run(app, _workbook(first), "--commit").exit_code == 0
    second = str(tmp_path / "second")
    os.makedirs(second)
    path = _replacement(second)
    wb = openpyxl.load_workbook(path)
    wb["8 Trainers"]["E3"] = "05000000000"        # Meena's school isn't anywhere
    wb.save(path)
    r = _run(app, path, "--replace", "--commit")
    assert r.exit_code == 1 and "8 Trainers, row 3: School with UDISE code '05000000000'" in r.output
    assert db.session.query(School).filter_by(is_deleted=True).count() == 0
    assert db.session.query(User).filter_by(email="ravi.negi@x.com").one().status == "active"


def test_wipe_removes_everything_then_loads_the_workbook_with_new_logins_for_all(app, org_admin, tmp_path):
    """--wipe: every record of the organisation is removed from the database -
    not hidden - except the organisation, its org admins, the super admin, the
    set-up lists and the curriculum. Then the workbook loads into the empty
    organisation: nothing old is reused, so every person gets a new login and
    password; a trainer with no school and lab still stays where they were."""
    from app.models.geography import Principal, State
    from app.models.lab import Module
    from app.models.masters import JobRole, Sector
    from app.models.student import Student
    first = str(tmp_path / "first")
    os.makedirs(first)
    assert _run(app, _workbook(first), "--commit").exit_code == 0
    org_id = org_admin.organisation_id
    one = db.session.query(School).filter_by(udise_code="05090517902").one()
    old_lab = db.session.query(Lab).filter_by(school_id=one.id).one()
    asha = db.session.query(User).filter_by(email="asha.rawat@x.com").one()
    asha.set_password("Mine@12345")                  # she has set her own
    org_admin.school_id = one.id                     # a kept login pointing at a school that goes
    dept = User(organisation_id=org_id, full_name="Dept", email="dept@x.com", role="DEPT")
    dept.set_password("Password@123")
    module = Module(organisation_id=org_id, job_role_id=old_lab.job_role_9_10_id, name="Module 1")
    db.session.add_all([dept, module, Student(organisation_id=org_id, school_id=one.id, lab_id=old_lab.id,
                                              job_role_id=old_lab.job_role_9_10_id, class_grade="9", section="A",
                                              roll_number="1", first_name="Kid"),
                        Notification(organisation_id=org_id, user_id=asha.id, title="Hello")])
    db.session.commit()
    asha_id, oa_id, one_id, old_lab_id = asha.id, org_admin.id, one.id, old_lab.id
    old_audit = db.session.query(AuditLog).filter_by(organisation_id=org_id).count()
    assert old_audit > 0
    kept_lists = {m: db.session.query(m).count() for m in (State, Sector, JobRole, Module)}
    before = _rows_per_table()

    second = str(tmp_path / "second")
    os.makedirs(second)
    path = _replacement(second)
    dry = _run(app, path, "--wipe")
    assert dry.exit_code == 0, dry.output
    assert "REMOVED (--wipe)" in dry.output and "removed" in dry.output and "No problems" in dry.output
    assert _rows_per_table() == before          # a dry run takes nothing away
    assert _run(app, path, "--wipe", "--replace").exit_code == 1

    r = _run(app, path, "--wipe", "--commit")
    assert r.exit_code == 0, r.output
    assert "switched back on" not in r.output
    assert "1 held back (not in the portal)" in r.output
    db.session.expire_all()

    # removed, not hidden: no old row is left anywhere
    assert db.session.query(Student).count() == 0 and db.session.query(Notification).count() == 0
    assert db.session.query(School).filter_by(is_deleted=True).count() == 0
    assert db.session.query(Lab).filter_by(is_deleted=True).count() == 0
    assert db.session.get(Lab, old_lab_id) is None and db.session.get(User, asha_id) is None
    assert {s.udise_code for s in db.session.query(School)} == {"05090517902", "05090517904"}
    assert db.session.query(School).filter_by(udise_code="05090517902").one().id != one_id
    for email in ("ravi.negi@x.com", "dept@x.com"):
        assert db.session.query(User).filter_by(email=email).count() == 0
    # the old audit trail of the organisation went too; the wipe itself is recorded
    trail = db.session.query(AuditLog).filter_by(organisation_id=org_id)
    assert trail.filter(AuditLog.entity == "organisation").count() == 1
    # kept: the org admin (link to the old school cut), the super admin, the set-up lists, the curriculum
    oa = db.session.get(User, oa_id)
    assert oa is not None and oa.school_id is None
    assert {m: db.session.query(m).count() for m in (State, Sector, JobRole, Module)} == kept_lists
    client = app.test_client()
    signed = lambda email, pw: client.post("/api/auth/login", json={"email": email, "password": pw}).status_code  # noqa: E731
    assert signed("oa@x.com", "Password@123") == 200 and signed("sa@x.com", "Password@123") == 200
    assert signed("dept@x.com", "Password@123") == 401

    # Asha: a new login - her old password no longer works - on GIC One's new IT lab, teaching what she taught
    asha_now = db.session.query(Trainer).filter_by(email="asha.rawat@x.com").one()
    new_lab = db.session.query(Lab).filter_by(school_id=asha_now.school_id).one()
    assert (asha_now.lab_id, len(asha_now.job_role_id_list)) == (new_lab.id, 2)
    assert asha_now.user_id != asha_id
    assert signed("asha.rawat@x.com", "Mine@12345") == 401
    book = openpyxl.load_workbook(glob.glob(os.path.join(second, "Abhiyudhya Logins - *.xlsx"))[0])
    vts = {r[2]: r[3] for r in book["VT Logins"].iter_rows(min_row=2, values_only=True)}
    assert set(vts) == {"asha.rawat@x.com", "meena@x.com"}
    assert signed("asha.rawat@x.com", vts["asha.rawat@x.com"]) == 200
    assert [r[2] for r in book["Principal Logins"].iter_rows(min_row=2, values_only=True)] == ["one@x.com"]
    assert db.session.query(Principal).count() == 1

    # the same workbook again, without --wipe, finds it all there
    again = _run(app, path)
    assert again.exit_code == 0 and "No problems" in again.output, again.output


def test_a_problem_in_a_wipe_removes_nothing(app, org_admin, tmp_path):
    first = str(tmp_path / "first")
    os.makedirs(first)
    assert _run(app, _workbook(first), "--commit").exit_code == 0
    before = _rows_per_table()
    second = str(tmp_path / "second")
    os.makedirs(second)
    path = _replacement(second)
    wb = openpyxl.load_workbook(path)
    wb["8 Trainers"]["E3"] = "05000000000"        # Meena's school isn't anywhere
    wb.save(path)
    r = _run(app, path, "--wipe", "--commit")
    assert r.exit_code == 1 and "8 Trainers, row 3: School with UDISE code '05000000000'" in r.output
    db.session.expire_all()
    assert _rows_per_table() == before
    assert db.session.query(User).filter_by(email="ravi.negi@x.com").one().status == "active"
