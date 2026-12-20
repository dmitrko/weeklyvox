"""номинации независимы: plus_person_id / minus_person_id могут быть пустыми

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("votes") as b:
        b.alter_column("plus_person_id", existing_type=sa.Integer, nullable=True)
        b.alter_column("minus_person_id", existing_type=sa.Integer, nullable=True)


def downgrade():
    with op.batch_alter_table("votes") as b:
        b.alter_column("minus_person_id", existing_type=sa.Integer, nullable=False)
        b.alter_column("plus_person_id", existing_type=sa.Integer, nullable=False)
