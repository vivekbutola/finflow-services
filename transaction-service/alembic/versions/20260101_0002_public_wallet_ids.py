"""Change transaction wallet identifiers to public wallet IDs.

Revision ID: 0002
Revises: 0001
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op


revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ensure_empty_transactions() -> None:
    op.execute(
        "LOCK TABLE transactions IN ACCESS EXCLUSIVE MODE"
    )

    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM transactions) THEN
                RAISE EXCEPTION
                    'Migration blocked: existing transactions require wallet ID mapping';
            END IF;
        END $$;
    """)


def upgrade() -> None:
    _ensure_empty_transactions()
    op.drop_constraint("ck_transactions_distinct_wallets", "transactions", type_="check")

    for column in ("from_wallet_id", "to_wallet_id"):
        op.alter_column(
            "transactions",
            column,
            existing_type=postgresql.UUID(as_uuid=True),
            type_=sa.String(length=32),
            existing_nullable=False,
            postgresql_using=f"{column}::text",
        )

    op.create_check_constraint(
        "ck_transactions_distinct_wallets", "transactions", "from_wallet_id != to_wallet_id"
    )


def downgrade() -> None:
    _ensure_empty_transactions()
    op.drop_constraint("ck_transactions_distinct_wallets", "transactions", type_="check")

    for column in ("from_wallet_id", "to_wallet_id"):
        op.alter_column(
            "transactions",
            column,
            existing_type=sa.String(length=32),
            type_=postgresql.UUID(as_uuid=True),
            existing_nullable=False,
            postgresql_using=f"{column}::uuid",
        )

    op.create_check_constraint(
        "ck_transactions_distinct_wallets", "transactions", "from_wallet_id != to_wallet_id"
    )
