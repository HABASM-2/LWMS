"""Add reusable signatures for chairs and store managers."""
from alembic import op

from app.models import StorePersonalSignature

revision = '0025_store_personal_signatures'
down_revision = '0024_store_controller_role'
branch_labels = None
depends_on = None


def upgrade():
    StorePersonalSignature.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table('store_personal_signatures')
