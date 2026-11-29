"""humidity monitors per area

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('ha_config', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('humidity_label', sa.String(length=128), nullable=False, server_default='humidity')
        )
    with op.batch_alter_table('ha_devices', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('is_humidity_monitor', sa.Boolean(), nullable=False, server_default=sa.false())
        )
    with op.batch_alter_table('areas', schema=None) as batch_op:
        batch_op.add_column(sa.Column('humidity_monitor_device_id', sa.String(length=64), nullable=True))
        batch_op.create_index(
            batch_op.f('ix_areas_humidity_monitor_device_id'), ['humidity_monitor_device_id'], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table('areas', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_areas_humidity_monitor_device_id'))
        batch_op.drop_column('humidity_monitor_device_id')
    with op.batch_alter_table('ha_devices', schema=None) as batch_op:
        batch_op.drop_column('is_humidity_monitor')
    with op.batch_alter_table('ha_config', schema=None) as batch_op:
        batch_op.drop_column('humidity_label')
