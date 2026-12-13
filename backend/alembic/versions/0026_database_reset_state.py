"""Track the authentication generation across Dean database resets."""
from alembic import op
from app.models import DatabaseResetState

revision = '0026_database_reset_state'
down_revision = '0025_store_personal_signatures'
branch_labels = None
depends_on = None


def upgrade():
    DatabaseResetState.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table('database_reset_state')
