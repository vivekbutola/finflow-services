from app.models.payment import PaymentStatus, is_transition_allowed


def test_created_can_move_to_pending() -> None:
    assert is_transition_allowed(PaymentStatus.CREATED, PaymentStatus.PENDING)


def test_created_cannot_jump_to_succeeded() -> None:
    assert not is_transition_allowed(PaymentStatus.CREATED, PaymentStatus.SUCCEEDED)


def test_processing_can_succeed_or_fail() -> None:
    assert is_transition_allowed(PaymentStatus.PROCESSING, PaymentStatus.SUCCEEDED)
    assert is_transition_allowed(PaymentStatus.PROCESSING, PaymentStatus.FAILED)


def test_terminal_states_have_no_outgoing_transitions() -> None:
    for terminal in (PaymentStatus.FAILED, PaymentStatus.CANCELLED, PaymentStatus.REFUNDED):
        for target in PaymentStatus:
            assert not is_transition_allowed(terminal, target)


def test_failed_payment_cannot_become_succeeded() -> None:
    assert not is_transition_allowed(PaymentStatus.FAILED, PaymentStatus.SUCCEEDED)


def test_succeeded_can_move_toward_refund_states() -> None:
    assert is_transition_allowed(PaymentStatus.SUCCEEDED, PaymentStatus.REFUND_PENDING)
    assert is_transition_allowed(PaymentStatus.SUCCEEDED, PaymentStatus.PARTIALLY_REFUNDED)
    assert is_transition_allowed(PaymentStatus.SUCCEEDED, PaymentStatus.REFUNDED)


def test_pending_can_be_cancelled() -> None:
    assert is_transition_allowed(PaymentStatus.PENDING, PaymentStatus.CANCELLED)


def test_processing_cannot_be_cancelled() -> None:
    assert not is_transition_allowed(PaymentStatus.PROCESSING, PaymentStatus.CANCELLED)
