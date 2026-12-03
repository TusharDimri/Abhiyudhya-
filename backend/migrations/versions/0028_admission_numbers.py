"""every student has an admission number

Admission numbers are given by the app now, never typed in, so a student
added without one would stay without one for good. This gives each of them
the number the app would have: the year their academic year starts, then a
running number within their school ("20260001", "20260002" ...), in the order
they were added - deleted students included, so one restored has a number too.
Numbers already there are never changed, and never given twice: a new number
steps over every number the school already has (api/students.py,
next_admission_numbers, does the same for students added from now on).

Safe to run again - it only fills numbers that are missing. Downgrading leaves
the numbers in place.

Revision ID: 0028_admission_numbers
Revises: 0027_mapp_lab
Create Date: 2026-12-03 12:00:00

"""
import re

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0028_admission_numbers'
down_revision = '0027_mapp_lab'
branch_labels = None
depends_on = None


def _year_starts(row):
    """The year a student's academic year starts: from the academic year
    itself ("2026-27"), else from when they were enrolled or added (an
    academic year starts in April)."""
    year = (row.academic_year or "").strip()
    if re.match(r"^\d{4}", year):
        return year[:4]
    when = row.date_of_enrolment or row.created_at
    return str(when.year if when.month >= 4 else when.year - 1)


def upgrade():
    conn = op.get_bind()
    missing = conn.execute(sa.text("""
        SELECT id, school_id, academic_year, date_of_enrolment, created_at
        FROM student
        WHERE admission_number IS NULL OR btrim(admission_number) = ''
        ORDER BY school_id, created_at, id
    """)).fetchall()
    if not missing:
        return

    taken = {}                       # school -> every number it already has
    for school_id, number in conn.execute(sa.text("""
            SELECT school_id, btrim(admission_number) FROM student
            WHERE admission_number IS NOT NULL AND btrim(admission_number) <> ''""")):
        taken.setdefault(school_id, set()).add(number)

    last = {}                        # (school, year) -> the last running number used
    given = []
    for row in missing:
        prefix = _year_starts(row)
        numbers = taken.setdefault(row.school_id, set())
        key = (row.school_id, prefix)
        if key not in last:
            pattern = re.compile(rf"^{re.escape(prefix)}(\d{{4}})$")
            last[key] = max((int(m.group(1)) for a in numbers if (m := pattern.match(a))), default=0)
        n = last[key]
        while True:
            n += 1
            number = f"{prefix}{n:04d}"
            if number not in numbers:
                break
        last[key] = n
        numbers.add(number)
        given.append({"id": row.id, "number": number})

    conn.execute(sa.text("UPDATE student SET admission_number = :number WHERE id = :id"), given)


def downgrade():
    pass    # the numbers stay: they may already be printed or shared
