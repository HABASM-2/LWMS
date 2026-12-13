"""Add the Materials Store controller role."""
from alembic import op
import sqlalchemy as sa

revision = '0024_store_controller_role'
down_revision = '0023_store_request_signatures'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT id FROM roles WHERE name = 'store_controller'")).scalar_one_or_none() is not None:
        return
    op.execute(sa.text("INSERT INTO roles (name, permissions) VALUES ('store_controller', '[]')"))
    op.execute(sa.text("""
        INSERT INTO user_roles (user_id, role_id)
        SELECT membership.user_id, store_role.id
        FROM user_roles AS membership
        JOIN roles AS facility_role ON facility_role.id = membership.role_id
        CROSS JOIN roles AS store_role
        WHERE facility_role.name = 'coordinator' AND store_role.name = 'store_controller'
    """))


def downgrade():
    op.execute(sa.text("DELETE FROM user_roles WHERE role_id IN (SELECT id FROM roles WHERE name = 'store_controller')"))
    op.execute(sa.text("DELETE FROM roles WHERE name = 'store_controller'"))
