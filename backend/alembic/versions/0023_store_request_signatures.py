"""Add optional signatures to printable consumable requests."""
from alembic import op

from app.models import StoreRequestSignature

revision = '0023_store_request_signatures'
down_revision = '0022_dean_authorization_marks'
branch_labels = None
depends_on = None


def upgrade():
    StoreRequestSignature.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table('store_request_signatures')
