"""a trainer marked exited can't sign in

From this release a trainer's login is switched off when they're marked
exited (api/resource.py, sync_login). This does the same for the trainers
already marked exited: their logins are switched off - never removed; set
back to active or substitute, they're switched on again. A login still at
work on another trainer record (one not exited or deleted) stays on.

Revision ID: 0029_exited_trainers_signed_out
Revises: 0028_admission_numbers
Create Date: 2026-12-03 12:00:00

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = '0029_exited_trainers_signed_out'
down_revision = '0028_admission_numbers'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE app_user u SET status = 'disabled'
        WHERE u.status = 'active' AND u.is_deleted = false
          AND EXISTS (SELECT 1 FROM trainer t
                      WHERE t.user_id = u.id AND t.is_deleted = false AND t.trainer_status = 'exited')
          AND NOT EXISTS (SELECT 1 FROM trainer t
                          WHERE t.user_id = u.id AND t.is_deleted = false
                            AND (t.trainer_status IS NULL OR t.trainer_status <> 'exited'))
    """)


def downgrade():
    pass    # which logins were on before isn't kept; switch one on from Users if needed
