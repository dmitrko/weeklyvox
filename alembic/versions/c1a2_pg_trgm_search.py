"""pg_trgm + unaccent и триграммный индекс для поиска по имени (только PostgreSQL)

Revision ID: c1a2pgtrgm
Revises: b9f8f2cac000
"""
from alembic import op

revision = "c1a2pgtrgm"
down_revision = "b9f8f2cac000"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    op.execute("CREATE INDEX ix_persons_name_trgm ON persons USING gin (display_name gin_trgm_ops)")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_persons_name_trgm")
