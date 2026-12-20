"""антифрод: votes.net_hash, votes.base_weight, reactions.base_weight

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("votes", sa.Column("net_hash", sa.String(64), nullable=True))
    op.add_column("votes", sa.Column("base_weight", sa.Numeric(4, 3), nullable=False, server_default="1"))
    op.add_column("reactions", sa.Column("base_weight", sa.Numeric(4, 3), nullable=False, server_default="1"))
    op.create_index("ix_votes_net_hash", "votes", ["net_hash"])


def downgrade():
    op.drop_index("ix_votes_net_hash", "votes")
    op.drop_column("reactions", "base_weight")
    op.drop_column("votes", "base_weight")
    op.drop_column("votes", "net_hash")
