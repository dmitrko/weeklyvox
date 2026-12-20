"""модерация: admins, скрытие комментариев, ручной вес, контакт в запросе на удаление

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("admins",
                    sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("login", sa.String(64), nullable=False, unique=True),
                    sa.Column("totp_secret", sa.String(64), nullable=False),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.add_column("votes", sa.Column("weight_manual", sa.Numeric(4, 3), nullable=True))
    op.add_column("votes", sa.Column("plus_hidden", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("votes", sa.Column("minus_hidden", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("takedown_requests", sa.Column("contact", sa.String(200), nullable=False, server_default=""))


def downgrade():
    op.drop_column("takedown_requests", "contact")
    op.drop_column("votes", "minus_hidden")
    op.drop_column("votes", "plus_hidden")
    op.drop_column("votes", "weight_manual")
    op.drop_table("admins")
