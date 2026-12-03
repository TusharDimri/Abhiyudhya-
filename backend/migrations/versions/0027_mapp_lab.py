"""a MAPP belongs to the lab (the class) it was filed for

monthly_attendance_report.lab_id: the lab of the trainer who uploaded it, so
it stays with the class when they leave and their replacement sees it.
Existing MAPPs take their trainer's lab.

Revision ID: 0027_mapp_lab
Revises: 0026_attendance_punch
Create Date: 2026-12-03 12:00:00

"""
from alembic import op
import sqlalchemy as sa

import app.models.base


# revision identifiers, used by Alembic.
revision = '0027_mapp_lab'
down_revision = '0026_attendance_punch'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('monthly_attendance_report', sa.Column('lab_id', app.models.base.GUID(), nullable=True))
    op.create_index('ix_monthly_attendance_report_lab_id', 'monthly_attendance_report', ['lab_id'])
    op.create_foreign_key('monthly_attendance_report_lab_id_fkey', 'monthly_attendance_report',
                          'lab', ['lab_id'], ['id'])
    op.execute("""
        UPDATE monthly_attendance_report m SET lab_id = t.lab_id
        FROM trainer t
        WHERE t.id = m.trainer_id AND m.lab_id IS NULL
    """)


def downgrade():
    op.drop_constraint('monthly_attendance_report_lab_id_fkey', 'monthly_attendance_report', type_='foreignkey')
    op.drop_index('ix_monthly_attendance_report_lab_id', table_name='monthly_attendance_report')
    op.drop_column('monthly_attendance_report', 'lab_id')
