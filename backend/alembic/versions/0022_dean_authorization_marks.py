"""Store uploaded Dean marks and retain the version used for each approval."""
from alembic import op
import sqlalchemy as sa

from app.models import DeanAuthorizationMarks

revision = '0022_dean_authorization_marks'
down_revision = '0021_lecturer_role'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    DeanAuthorizationMarks.__table__.create(connection, checkfirst=True)
    columns = {column['name'] for column in sa.inspect(connection).get_columns('store_requests')}
    if 'dean_marks_id' not in columns:
        with op.batch_alter_table('store_requests') as batch:
            batch.add_column(sa.Column('dean_marks_id', sa.Integer(), nullable=True))
            batch.create_foreign_key('fk_store_requests_dean_marks_id', 'dean_authorization_marks',
                                     ['dean_marks_id'], ['id'])


def downgrade():
    convention = {'fk': 'fk_%(table_name)s_%(column_0_name)s'}
    with op.batch_alter_table('store_requests', naming_convention=convention) as batch:
        batch.drop_constraint('fk_store_requests_dean_marks_id', type_='foreignkey')
        batch.drop_column('dean_marks_id')
    op.drop_table('dean_authorization_marks')
