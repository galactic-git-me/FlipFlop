from types import SimpleNamespace

from app.services import customer_commitments


def _policies(returns: str) -> dict:
    return {"policies": {"returns": {"content": returns}}}


def test_build_return_window_replaces_a_custom_numeric_deadline(monkeypatch):
    monkeypatch.setattr(
        customer_commitments,
        "read_policies",
        lambda: _policies("Tell us within 30 days after delivery if you want to cancel."),
    )

    summary = customer_commitments.returns_summary(SimpleNamespace(return_days=60))

    assert "within 60 days after delivery" in summary
    assert "within 30 days after delivery" not in summary


def test_build_return_window_is_explicit_when_custom_copy_uses_other_wording(monkeypatch):
    monkeypatch.setattr(
        customer_commitments,
        "read_policies",
        lambda: _policies("Tell us no later than 30 calendar days from delivery."),
    )

    summary = customer_commitments.returns_summary(SimpleNamespace(return_days=60))

    assert "60 days after delivery" in summary
    assert "this longer period applies to this build" in summary
    assert "30 calendar days from delivery" in summary
