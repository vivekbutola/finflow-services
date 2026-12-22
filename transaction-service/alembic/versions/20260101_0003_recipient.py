"""Record the confirmed recipient for transaction access and refunds."""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.add_column("transactions", sa.Column("recipient_user_id", sa.Uuid(), nullable=True))
    op.create_index("ix_transactions_recipient_user_id", "transactions", ["recipient_user_id"])


def downgrade() -> None:
    op.drop_index("ix_transactions_recipient_user_id", table_name="transactions")
    op.drop_column("transactions", "recipient_user_id")
