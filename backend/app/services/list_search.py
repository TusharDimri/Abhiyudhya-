"""A list's search box: any words, matched against the record itself and the
places and people it belongs to.

Each word must be found somewhere - in one of the list's own searchable
fields (ResourceConfig.search), or in the name of the record's school (or
its UDISE code), district, lab, vocational trainer, student, equipment or
employer. So on Daily Attendance "pune" finds every record at a Pune school,
and "ramesh pune" Ramesh's records there. A record with a lab but no
trainer of its own (a field visit, a guest lecture, a student) is found by
the name of a trainer teaching in that lab.

The list itself is scoped first (rbac/scope.py), so a search only ever
narrows what this user may see. `search_by` names what a list can be
searched by, for the box's placeholder.
"""
from sqlalchemy import func, or_, select

MAX_WORDS = 6

# a list's own fields, as the placeholder names them
FIELD_WORDS = {
    "name": "name", "full_name": "name", "first_name": "name", "last_name": "name",
    "admission_number": "admission no.", "roll_number": "roll no.", "email": "email",
    "phone": "phone", "mobile": "phone", "udise_code": "UDISE code", "code": "code",
    "block": "block", "qp_code": "QP code", "label": "year", "org_code": "code",
    "legal_name": "name", "details": "details", "activity": "activity", "comment": "comment",
    "comments": "comments", "topic": "topic", "lecturer_name": "lecturer",
    "organisation_name": "organisation", "address": "address", "purpose": "purpose",
    "certificate_number": "certificate no.", "issue": "issue", "note": "note",
    "org_name": "employer", "poc_email": "email", "poc_mobile": "phone", "learning": "learning",
    "ojt_establishment": "establishment", "subject": "subject", "title": "title", "body": "text",
}


# links not searched on a list of these: a trainer is found by their own
# name, not by a colleague's in the same lab
_NOT_LINKS = {"trainer": ("lab_id", "trainer_id")}


def _like(word):
    escaped = word.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
    return f"%{escaped}%"


def _related(like):
    """Ids of the places and people whose name matches - one set per kind."""
    from app.models.geography import District, School
    from app.models.internship import Employer
    from app.models.lab import Lab, Trainer
    from app.models.operations import LabEquipment
    from app.models.student import Student

    districts = select(District.id).where(District.name.ilike(like))
    schools = select(School.id).where(or_(School.name.ilike(like), School.udise_code.ilike(like),
                                          School.district_id.in_(districts)))
    trainers = select(Trainer.id).where(or_(Trainer.full_name.ilike(like), Trainer.phone.ilike(like)))
    # a lab by its name, its school, or a trainer teaching in it
    taught_by = select(Trainer.lab_id).where(Trainer.full_name.ilike(like), Trainer.lab_id.isnot(None))
    labs = select(Lab.id).where(or_(Lab.name.ilike(like), Lab.school_id.in_(schools), Lab.id.in_(taught_by)))
    students = select(Student.id).where(or_(
        func.concat_ws(" ", Student.first_name, Student.last_name).ilike(like),
        Student.admission_number.ilike(like), Student.roll_number.ilike(like),
        Student.school_id.in_(schools), Student.lab_id.in_(labs)))
    equipment = select(LabEquipment.id).where(or_(LabEquipment.name.ilike(like),
                                                  LabEquipment.school_id.in_(schools),
                                                  LabEquipment.lab_id.in_(labs)))
    employers = select(Employer.id).where(Employer.org_name.ilike(like))
    return {
        "district_id": districts, "school_id": schools, "linked_school_id": schools,
        "lab_id": labs, "trainer_id": trainers, "student_id": students,
        "equipment_id": equipment, "employer_id": employers,
    }


def search_clause(model, own_fields, term):
    """The filter for `term` on a list of `model`, or None when there's
    nothing to search."""
    from sqlalchemy import and_
    words = " ".join((term or "").split()).split(" ")[:MAX_WORDS]
    words = [w for w in words if w]
    if not words:
        return None
    per_word = []
    for word in words:
        like = _like(word)
        clauses = [getattr(model, c).ilike(like) for c in own_fields if hasattr(model, c)]
        for column, ids in _related(like).items():
            if column in _NOT_LINKS.get(model.__tablename__, ()):
                continue
            if hasattr(model, column):
                clauses.append(getattr(model, column).in_(ids))
        if not clauses:
            return None
        per_word.append(or_(*clauses))
    return and_(*per_word)


def search_by(model, own_fields):
    """What a list can be searched by, in words: ["name", "school", "district", "VT"]."""
    words = [FIELD_WORDS.get(c, c.replace("_", " ")) for c in own_fields]
    has = lambda *cols: any(hasattr(model, c) for c in cols)   # noqa: E731
    if has("student_id"):
        words.append("student")
    if has("school_id", "linked_school_id", "lab_id", "student_id", "equipment_id"):
        words += ["school", "district"]
    elif has("district_id"):
        words.append("district")
    if has("trainer_id", "lab_id", "student_id", "equipment_id") and model.__tablename__ != "trainer":
        words.append("VT")
    if has("equipment_id"):
        words.append("equipment")
    if has("employer_id"):
        words.append("employer")
    return list(dict.fromkeys(words))
