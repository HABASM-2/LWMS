"""Add the lecturer scheduling role."""
from alembic import op
import sqlalchemy as sa

revision = '0021_lecturer_role'
down_revision = '0020_store_request_assignment'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("""
        INSERT INTO roles (name, permissions)
        SELECT 'lecturer', '[]'
        WHERE NOT EXISTS (SELECT 1 FROM roles WHERE name = 'lecturer')
    """))


def downgrade():
    op.execute(sa.text("DELETE FROM user_roles WHERE role_id IN (SELECT id FROM roles WHERE name = 'lecturer')"))
    op.execute(sa.text("DELETE FROM roles WHERE name = 'lecturer'"))
