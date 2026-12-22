"""Compatibility hook. FinFlow statements use the Wallet ledger directly."""


class TransactionServiceClient:
    async def record_external_transaction(self, **kwargs) -> bool:
        # No external transaction endpoint exists. Never impersonate a user.
        return False
