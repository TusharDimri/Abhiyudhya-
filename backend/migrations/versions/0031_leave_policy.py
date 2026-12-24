"""an organisation's leave policy

organisation.leave_policy_*: the PDF the org admin uploads (and replaces) on
the Leave Policy page, which trainers and coordinators read. A replaced file
stays in storage; the audit log keeps its key.

Revision ID: 0031_leave_policy
Revises: 0030_trainer_remark
Create Date: 2026-12-24 12:00:00

"""
from alembic import op
import sqlalchemy as sa

import app.models.base


# revision identifiers, used by Alembic.
revision = '0031_leave_policy'
down_revision = '0030_trainer_remark'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('organisation') as batch:
        batch.add_column(sa.Column('leave_policy_url', sa.String(length=500), nullable=True))
        batch.add_column(sa.Column('leave_policy_name', sa.String(length=200), nullable=True))
        batch.add_column(sa.Column('leave_policy_updated_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('leave_policy_updated_by', app.models.base.GUID(), nullable=True))


def downgrade():
    with op.batch_alter_table('organisation') as batch:
        batch.drop_column('leave_policy_updated_by')
        batch.drop_column('leave_policy_updated_at')
        batch.drop_column('leave_policy_name')
        batch.drop_column('leave_policy_url')
