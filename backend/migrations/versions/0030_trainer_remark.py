"""an org admin's remark on a vocational trainer's performance

trainer_remark: written from the Remark button on the Trainers list, dated
and timed as it is sent (India time), and sent to the trainer as a
notification. Never changed once sent.

Revision ID: 0030_trainer_remark
Revises: 0029_exited_trainers_signed_out
Create Date: 2026-12-04 12:00:00

"""
from alembic import op
import sqlalchemy as sa

import app.models.base


# revision identifiers, used by Alembic.
revision = '0030_trainer_remark'
down_revision = '0029_exited_trainers_signed_out'
branch_labels = None
depends_on = None

INDEXED = ('is_deleted', 'organisation_id', 'status', 'trainer_id')


def upgrade():
    op.create_table('trainer_remark',
    sa.Column('organisation_id', app.models.base.GUID(), nullable=False),
    sa.Column('trainer_id', app.models.base.GUID(), nullable=False),
    sa.Column('remark', sa.Text(), nullable=False),
    sa.Column('remark_date', sa.Date(), nullable=False),
    sa.Column('remark_time', sa.Time(), nullable=False),
    sa.Column('id', app.models.base.GUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.Column('created_by', app.models.base.GUID(), nullable=True),
    sa.Column('updated_by', app.models.base.GUID(), nullable=True),
    sa.Column('is_deleted', sa.Boolean(), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.ForeignKeyConstraint(['organisation_id'], ['organisation.id'], ),
    sa.ForeignKeyConstraint(['trainer_id'], ['trainer.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('trainer_remark', schema=None) as batch_op:
        for col in INDEXED:
            batch_op.create_index(batch_op.f(f'ix_trainer_remark_{col}'), [col], unique=False)


def downgrade():
    with op.batch_alter_table('trainer_remark', schema=None) as batch_op:
        for col in INDEXED:
            batch_op.drop_index(batch_op.f(f'ix_trainer_remark_{col}'))
    op.drop_table('trainer_remark')
