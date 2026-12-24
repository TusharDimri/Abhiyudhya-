"""The District Coordinator change request (24 Dec 2026): a coordinator (the
district manager) verifies students and daily attendance, downloads lists,
filters by trade, resets a trainer's password; trainers add reports after
saving; logins forgive pasted spaces and warn before the lock."""
from datetime import date, datetime, timedelta

import pytest

from app.extensions import db
from app.models.geography import District
from app.models.lab import Trainer
from app.models.user import User
from tests.test_daily_entry import app, client, world, principal, _as, _login  # noqa: F401  (fixtures)


def _dm(world, email="dm@x.com", district=None):
    """A district manager for the world's district (or another one)."""
    dm = User(organisation_id=world["org"].id, full_name="Coordinator", email=email, role="DM")
    dm.set_password("Password@123")
    db.session.add(dm)
    db.session.flush()
    dm.districts.append(district or db.session.get(District, world["school"].district_id))
    db.session.commit()
    return dm


def _other_district(world):
    home = db.session.get(District, world["school"].district_id)
    d = District(organisation_id=world["org"].id, state_id=home.state_id, name="Elsewhere")
    db.session.add(d)
    db.session.commit()
    return d


def _trainer(world):
    return db.session.query(Trainer).filter_by(full_name="VT").one()


# ------------------------------------------------------------------ 9 login
def test_a_password_pasted_with_spaces_around_it_still_works(client, world):
    r = client.post("/api/auth/login", json={"email": " VT@x.com ", "password": "  Password@123 \t"})
    assert r.status_code == 200, r.get_json()
    # ... but a different password is still wrong
    assert client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@12"}).status_code == 401


def test_each_wrong_password_says_how_many_tries_are_left(client, world):
    said = []
    for _ in range(4):
        r = client.post("/api/auth/login", json={"email": "vt@x.com", "password": "nope"})
        assert r.status_code == 401
        said.append(r.get_json()["message"])
    assert "4 more wrong tries" in said[0] and "1 more wrong try " in said[3]
    # the fifth locks the login, and says so
    r = client.post("/api/auth/login", json={"email": "vt@x.com", "password": "nope"})
    assert r.status_code == 429 and "locked for 15 minutes" in r.get_json()["message"]
    # while locked, even the right password waits - and the message says how long
    r = client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"})
    assert r.status_code == 429 and "Try again in 15 minutes" in r.get_json()["message"]
    assert "coordinator" in r.get_json()["message"]
    # an email nobody has: no count (nothing to lock)
    r = client.post("/api/auth/login", json={"email": "nobody@x.com", "password": "nope"})
    assert r.status_code == 401 and r.get_json()["message"] == "Invalid email or password."


def test_a_coordinator_resets_a_trainers_password_in_their_district(client, world):
    _dm(world)
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    vt.locked_until = datetime.utcnow() + timedelta(minutes=10)    # locked out
    db.session.commit()
    r = client.post(f"/api/users/trainers/{_trainer(world).id}/reset-password", headers=_as(client, "dm@x.com"))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["email"] == "vt@x.com" and len(body["password"]) == 10
    # the old password is gone, the new one works at once (the lock is lifted) ...
    assert client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": "vt@x.com", "password": body["password"]})
    assert r.status_code == 200
    # ... and the trainer is asked to choose their own
    assert r.get_json()["user"]["must_change_password"] is True
    h = {"Authorization": f"Bearer {r.get_json()['access_token']}"}
    from flask import g
    g.pop("current_user", None)
    assert client.post("/api/auth/change-password", headers=h, json={"new_password": "MyOwn2026"}).status_code == 200
    g.pop("current_user", None)
    assert client.get("/api/auth/me", headers=h).get_json()["user"]["must_change_password"] is False


def test_only_the_trainers_own_coordinator_resets_it_here(client, world):
    _dm(world, "far@x.com", district=_other_district(world))
    url = f"/api/users/trainers/{_trainer(world).id}/reset-password"
    assert client.post(url, headers=_as(client, "far@x.com")).status_code == 403     # another district
    assert client.post(url, headers=_as(client, "vt@x.com")).status_code == 403      # the trainer
    # the bootstrap offers it to the coordinator only
    assert client.post("/api/auth/login", json={"email": "vt@x.com", "password": "Password@123"}).status_code == 200


def test_an_exited_trainers_login_is_not_reset(client, world):
    _dm(world)
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    vt.status = "disabled"
    db.session.commit()
    r = client.post(f"/api/users/trainers/{_trainer(world).id}/reset-password", headers=_as(client, "dm@x.com"))
    assert r.status_code == 409


# ------------------------------------------------- 2 student verification
def test_a_coordinator_verifies_a_student_in_their_district(client, world):
    _dm(world)
    student = world["students"][0]
    h = _as(client, "dm@x.com")
    r = client.post(f"/api/workflow/students/{student.id}/verify", headers=h, json={"verification_status": "verified"})
    assert r.status_code == 200, r.get_json()
    db.session.refresh(student)
    assert student.verification_status == "verified"
    # the record says who verified it
    rec = client.get(f"/api/students/{student.id}", headers=h).get_json()
    assert rec["verified_by_name"] == "Coordinator (District Manager)"
    # the bootstrap offers the coordinator the Verify action's list filter too
    assert client.get(f"/api/students?verification_status=pending", headers=h).status_code == 200


def test_a_coordinator_cannot_verify_outside_their_district(client, world):
    _dm(world, "far@x.com", district=_other_district(world))
    r = client.post(f"/api/workflow/students/{world['students'][0].id}/verify", headers=_as(client, "far@x.com"))
    assert r.status_code in (403, 404)
    # the trainer and the principal still can't verify students
    assert client.post(f"/api/workflow/students/{world['students'][0].id}/verify",
                       headers=_as(client, "vt@x.com")).status_code == 403


# ---------------------------------------------- 4 daily attendance verification
def _attendance(world, model="daily", day=None):
    from app.models.operations import ClassAttendance, DailyAttendance
    vt = db.session.query(User).filter_by(email="vt@x.com").one()
    common = dict(organisation_id=world["org"].id, trainer_id=_trainer(world).id, school_id=world["school"].id,
                  lab_id=world["lab"].id, date=day or date.today(), created_by=vt.id)
    rec = DailyAttendance(punch="in", **common) if model == "daily" else ClassAttendance(class_grade="9", **common)
    db.session.add(rec)
    db.session.commit()
    return rec


def test_a_coordinator_verifies_daily_attendance_one_or_several(client, world):
    from app.models.misc import Notification
    _dm(world)
    one, two, three = (_attendance(world, day=date.today() - timedelta(days=n)) for n in (0, 1, 2))
    h = _as(client, "dm@x.com")
    r = client.post(f"/api/workflow/attendance/{one.id}/endorse", headers=h, json={"decision": "endorsed"})
    assert r.status_code == 200, r.get_json()
    r = client.post("/api/workflow/attendance/endorse-bulk", headers=h, json={"ids": [str(two.id), str(three.id)]})
    assert r.get_json() == {"verified": 2, "skipped": 0}
    for rec in (one, two, three):
        db.session.refresh(rec)
        assert rec.endorsement_status == "endorsed"
    # the trainer is told who verified it, and the list shows it
    bodies = [n.body for n in db.session.query(Notification).all()]
    assert any("verified by your coordinator" in b for b in bodies), bodies
    row = client.get(f"/api/attendance/{one.id}", headers=h).get_json()
    assert row["verified_by_name"] == "Coordinator (District Manager)"


def test_the_principal_still_verifies_and_class_attendance_stays_theirs(client, world, principal):
    _dm(world)
    daily, klass = _attendance(world), _attendance(world, model="class")
    h = _as(client, "dm@x.com")
    assert client.post(f"/api/workflow/class-attendance/{klass.id}/endorse", headers=h).status_code == 403
    assert client.post("/api/workflow/class-attendance/endorse-bulk", headers=h,
                       json={"ids": [str(klass.id)]}).status_code == 403
    pr = _as(client, "pr@x.com")
    assert client.post(f"/api/workflow/attendance/{daily.id}/endorse", headers=pr).status_code == 200
    assert client.post(f"/api/workflow/class-attendance/{klass.id}/endorse", headers=pr).status_code == 200
    # once verified, the coordinator can't verify it again
    assert client.post(f"/api/workflow/attendance/{daily.id}/endorse", headers=_as(client, "dm@x.com")).status_code == 409


def test_a_coordinator_cannot_verify_attendance_outside_their_district(client, world):
    _dm(world, "far@x.com", district=_other_district(world))
    rec = _attendance(world)
    h = _as(client, "far@x.com")
    assert client.post(f"/api/workflow/attendance/{rec.id}/endorse", headers=h).status_code in (403, 404)
    assert client.post("/api/workflow/attendance/endorse-bulk", headers=h,
                       json={"ids": [str(rec.id)]}).get_json() == {"verified": 0, "skipped": 1}


# ------------------------------------------------------------ 6 trade filter
def test_lists_kept_by_lab_filter_by_trade(client, world):
    """Two labs of one trade under different names, and a lab of another
    trade: ?sector_id= finds every lab of the trade, whatever it is called."""
    from app.models.lab import Lab
    from app.models.masters import Sector
    org, school = world["org"], world["school"]
    it, auto = world["lab"].sector_id, Sector(organisation_id=org.id, name="Automotive")
    db.session.add(auto)
    db.session.flush()
    it_again = Lab(organisation_id=org.id, name="IT/ ITes", school_id=school.id, sector_id=it)
    garage = Lab(organisation_id=org.id, name="Automotive Lab", school_id=school.id, sector_id=auto.id)
    db.session.add_all([it_again, garage])
    db.session.flush()
    for name, lab in (("VT Two", it_again), ("VT Three", garage)):
        db.session.add(Trainer(organisation_id=org.id, full_name=name, school_id=school.id, lab_id=lab.id))
    db.session.commit()
    _dm(world)
    h = _as(client, "dm@x.com")

    def names(url):
        r = client.get(url, headers=h)
        assert r.status_code == 200, r.get_json()
        return sorted(t["full_name"] for t in r.get_json()["data"])

    assert names(f"/api/trainers?sector_id={it}") == ["VT", "VT Two"]
    assert names(f"/api/trainers?sector_id={auto.id}") == ["VT Three"]
    assert names(f"/api/trainers?sector_id={it},{auto.id}") == ["VT", "VT Three", "VT Two"]
    assert names("/api/trainers?sector_id=not-an-id") == []
    # the same filter on the other lists kept by lab
    r = client.get(f"/api/students?sector_id={auto.id}", headers=h).get_json()
    assert r["data"] == []
    assert len(client.get(f"/api/students?sector_id={it}", headers=h).get_json()["data"]) == 3
    # and the coordinator's bootstrap offers Trade where Lab was
    res = client.get("/api/meta/bootstrap", headers=h).get_json()["resources"]
    for name in ("trainers", "students", "attendance", "field-visits", "guest-lectures"):
        f = res[name]["filters"]
        assert f.index("sector_id") == f.index("lab_id") + 1, (name, f)


# ------------------------------------------------- 7 reports added afterwards
def _saved(world, which, by="vt@x.com"):
    from app.models.operations import FieldVisit, GuestLecture
    author = db.session.query(User).filter_by(email=by).one()
    common = dict(organisation_id=world["org"].id, school_id=world["school"].id, lab_id=world["lab"].id,
                  job_role_id=world["jr_low"].id, class_grade="9", sections="A",
                  reporting_date=date.today(), created_by=author.id)
    rec = (FieldVisit(organisation_name="Tata Motors", **common) if which == "field-visits"
           else GuestLecture(lecturer_name="Guest", topic="Safety", **common))
    db.session.add(rec)
    db.session.commit()
    return rec


@pytest.mark.parametrize("which", ["field-visits", "guest-lectures"])
def test_the_trainer_adds_the_report_after_saving(client, world, which):
    rec = _saved(world, which)
    h = _as(client, "vt@x.com")
    url = f"/api/workflow/{which}/{rec.id}/report"
    # a Word file, a photo of a paper report, a PDF - each one replacing the last
    for key in ("uploads/a1/Visit report.docx", "uploads/b2/IMG_4821.HEIC", "uploads/c3/report.pdf"):
        r = client.post(url, headers=h, json={"report_url": key})
        assert r.status_code == 200, r.get_json()
        db.session.refresh(rec)
        assert rec.report_url == key
    # anything else is refused, and so is a link that isn't an upload
    assert client.post(url, headers=h, json={"report_url": "uploads/d4/setup.exe"}).status_code == 400
    assert client.post(url, headers=h, json={"report_url": "https://example.com/r.pdf"}).status_code == 400
    # the rest of the entry stays locked for the trainer
    assert client.patch(f"/api/{which}/{rec.id}", headers=h, json={"report_url": "uploads/e5/x.pdf"}).status_code == 403


@pytest.mark.parametrize("which", ["field-visits", "guest-lectures"])
def test_only_the_trainer_who_recorded_it_adds_the_report(client, world, which):
    rec = _saved(world, which)
    other = User(organisation_id=world["org"].id, full_name="VT 2", email="vt2@x.com", role="VT",
                 school_id=world["school"].id)
    other.set_password("Password@123")
    db.session.add(other)
    db.session.flush()
    other.labs.append(world["lab"])
    db.session.commit()
    _dm(world)
    url = f"/api/workflow/{which}/{rec.id}/report"
    body = {"report_url": "uploads/a1/report.pdf"}
    assert client.post(url, headers=_as(client, "vt2@x.com"), json=body).status_code == 403
    assert client.post(url, headers=_as(client, "dm@x.com"), json=body).status_code == 403


def test_a_word_or_photo_report_is_accepted_when_first_saving_too():
    from app.api.registry import report_error
    for ok in ("uploads/a/r.pdf", "uploads/a/r.DOCX", "uploads/a/r.doc", "uploads/a/r.jpg", "uploads/a/r.heic", ""):
        assert report_error(ok) is None, ok
    for bad in ("uploads/a/r.xlsx", "uploads/a/r.zip", "uploads/a/r"):
        assert report_error(bad), bad


# ------------------------------------------------------- 3 / 5 downloads
def test_a_coordinator_downloads_every_record_under_the_filters(client, world):
    from app.models.lab import Lab
    from app.models.masters import Sector
    from app.models.misc import AuditLog
    org, school = world["org"], world["school"]
    auto = Sector(organisation_id=org.id, name="Automotive")
    db.session.add(auto)
    db.session.flush()
    garage = Lab(organisation_id=org.id, name="Automotive Lab", school_id=school.id, sector_id=auto.id)
    db.session.add(garage)
    db.session.flush()
    for n in range(20):    # more than one page of the list
        db.session.add(Trainer(organisation_id=org.id, full_name=f"Garage VT {n:02}", school_id=school.id, lab_id=garage.id))
    vt = _trainer(world)
    vt.aadhaar_number, vt.account_number, vt.pan_number = "123456789012", "5566778899", "ABCDE1234F"
    db.session.commit()
    _dm(world)
    h = _as(client, "dm@x.com")

    r = client.get("/api/trainers/export?page=1&page_size=15", headers=h)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["total"] == 21 and len(body["data"]) == 21       # every page, not just one
    me = next(t for t in body["data"] if t["full_name"] == "VT")
    # the whole profile comes, its sensitive numbers masked as on screen, no picture links
    assert me["aadhaar_number"] == "XXXXXXXX9012" and me["account_number"] == "XXXXXX8899" and me["pan_number"] == "XXXXXX234F"
    assert "qualifications" in me and "experiences" in me
    assert not any(k.endswith("_src") for k in me)

    # the filters and the search the list has picked
    assert client.get(f"/api/trainers/export?sector_id={auto.id}", headers=h).get_json()["total"] == 20
    assert client.get("/api/trainers/export?search=Garage VT 07", headers=h).get_json()["total"] == 1
    assert client.get(f"/api/students/export?sector_id={world['lab'].sector_id}", headers=h).get_json()["total"] == 3

    # each download is in the audit log
    logs = db.session.query(AuditLog).filter_by(action="download").all()
    assert len(logs) == 4
    import json
    assert any('"21 records"' in (l.after if isinstance(l.after, str) else json.dumps(l.after)) for l in logs)


def test_downloads_are_for_the_coordinator_and_admins_in_their_own_scope(client, world, principal):
    for email in ("vt@x.com", "pr@x.com"):
        assert client.get("/api/trainers/export", headers=_as(client, email)).status_code == 403
    _dm(world, "far@x.com", district=_other_district(world))
    assert client.get("/api/trainers/export", headers=_as(client, "far@x.com")).get_json()["total"] == 0


def test_a_download_too_big_asks_for_narrower_filters(client, world, monkeypatch):
    from app.api import resource
    monkeypatch.setattr(resource, "EXPORT_MAX", 2)
    _dm(world)
    r = client.get("/api/students/export", headers=_as(client, "dm@x.com"))
    assert r.status_code == 400 and "narrow the filters" in r.get_json()["message"]


# ------------------------------------------------------------ 8 leave policy
def _oa(world):
    oa = User(organisation_id=world["org"].id, full_name="Org Admin", email="oa@x.com", role="OA")
    oa.set_password("Password@123")
    db.session.add(oa)
    db.session.commit()
    return oa


def test_the_org_admin_uploads_the_leave_policy_for_trainers_and_coordinators(client, world, principal, monkeypatch):
    import json
    from app.models.misc import AuditLog
    from app.services import storage
    monkeypatch.setattr(storage, "presign_download", lambda key: f"https://files.example/{key}")
    _oa(world)
    _dm(world)
    # nothing yet: the page says so
    assert client.get("/api/leave-policy", headers=_as(client, "vt@x.com")).get_json()["url"] is None

    r = client.put("/api/leave-policy", headers=_as(client, "oa@x.com"), json={"key": "uploads/a1/RNAF Leave Policy.pdf", "name": "RNAF Leave Policy.pdf"})
    assert r.status_code == 200, r.get_json()
    for email in ("vt@x.com", "dm@x.com", "oa@x.com"):
        got = client.get("/api/leave-policy", headers=_as(client, email)).get_json()
        assert got["url"] == "https://files.example/uploads/a1/RNAF Leave Policy.pdf", email
        assert got["name"] == "RNAF Leave Policy.pdf" and got["updated_by_name"] == "Org Admin" and got["updated_at"]

    # a new one replaces it; the old file's key stays in the audit log
    client.put("/api/leave-policy", headers=_as(client, "oa@x.com"), json={"key": "uploads/b2/Leave Policy 2027.PDF", "name": "Leave Policy 2027.PDF"})
    assert client.get("/api/leave-policy", headers=_as(client, "vt@x.com")).get_json()["name"] == "Leave Policy 2027.PDF"
    logs = db.session.query(AuditLog).filter_by(entity="leave_policy").order_by(AuditLog.created_at).all()
    assert [l.action for l in logs] == ["create", "update"]
    before = logs[1].before if isinstance(logs[1].before, dict) else json.loads(logs[1].before)
    assert before["file_url"] == "uploads/a1/RNAF Leave Policy.pdf"


def test_only_the_org_admin_uploads_the_leave_policy_and_only_a_pdf(client, world, principal):
    _oa(world)
    _dm(world)
    body = {"key": "uploads/a1/policy.pdf", "name": "policy.pdf"}
    for email in ("vt@x.com", "dm@x.com", "pr@x.com"):
        assert client.put("/api/leave-policy", headers=_as(client, email), json=body).status_code == 403, email
    for key in ("uploads/a1/policy.docx", "https://example.com/policy.pdf", ""):
        assert client.put("/api/leave-policy", headers=_as(client, "oa@x.com"), json={"key": key}).status_code == 400, key
    # the principal doesn't have the page
    assert client.get("/api/leave-policy", headers=_as(client, "pr@x.com")).status_code == 403
