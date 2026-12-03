"""Triage policy: permissive on real reports, firm on obvious noise."""
import pytest

from core import triage


def _model(**overrides):
    payload = {"is_valid": True, "non_grievance_type": "none", "rejection_reason": "",
               "category": "Sanitation", "severity": "High",
               "description": "Overflowing bin outside the ward office.",
               "confidence": 0.86}
    payload.update(overrides)
    return payload


def test_clear_grievance_is_accepted(monkeypatch):
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)

    decision = triage.classify(_model())

    assert decision["accepted"] is True
    assert decision["category"] == "Sanitation"
    assert decision["severity"] == "High"
    assert decision["needs_review"] is False


def test_soft_rejection_becomes_a_review_ticket(monkeypatch):
    """Old behaviour dropped the citizen; now the report survives."""
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)

    decision = triage.classify(_model(is_valid=False, confidence=0.3,
                                      rejection_reason="Image is a bit blurry"))

    assert decision["accepted"] is True
    assert decision["needs_review"] is True
    assert decision["reason"] == ""


@pytest.mark.parametrize("kind", triage.HARD_REJECT_TYPES)
def test_obvious_noise_is_rejected(monkeypatch, kind):
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)

    decision = triage.classify(_model(is_valid=False, non_grievance_type=kind))

    assert decision["accepted"] is False
    assert decision["reason"]
    assert "Send a photo of the problem" in triage.rejection_message(decision)


def test_missing_valid_flag_is_judged_on_content(monkeypatch):
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)
    payload = _model()
    payload.pop("is_valid")                      # model forgot the field

    decision = triage.classify(payload)

    assert decision["accepted"] is True


def test_unknown_category_falls_back_to_other(monkeypatch):
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)

    decision = triage.classify(_model(category="Flying Saucers", severity="severe",
                                      confidence=0.9))

    assert decision["category"] == "Other"
    assert decision["severity"] == "Medium"


def test_electricity_labels_are_kept(monkeypatch):
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)

    decision = triage.classify(_model(category="transformer damage"))

    assert decision["category"] == "Transformer Damage"


def test_ai_outage_does_not_lose_the_report(monkeypatch):
    monkeypatch.delenv("TRIAGE_FALLBACK_ON_ERROR", raising=False)

    decision = triage.classify(None)

    assert decision["accepted"] is True
    assert decision["category"] == "Other"
    assert decision["needs_review"] is True
    assert decision["description"] == triage.FALLBACK_DESCRIPTION


def test_ai_outage_can_be_made_strict(monkeypatch):
    monkeypatch.setenv("TRIAGE_FALLBACK_ON_ERROR", "false")

    decision = triage.classify(None)

    assert decision["accepted"] is False


def test_strict_mode_restores_old_behaviour(monkeypatch):
    monkeypatch.setenv("TRIAGE_STRICT_MODE", "true")

    decision = triage.classify(_model(is_valid=False, rejection_reason="Blurry"))

    assert decision["accepted"] is False
    assert decision["reason"] == "Blurry"
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)


def test_low_confidence_other_is_flagged_for_review(monkeypatch):
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)

    decision = triage.classify(_model(category="Other", confidence=0.2,
                                      description="Something looks broken."))

    assert decision["accepted"] is True
    assert decision["needs_review"] is True


def test_description_is_cleaned_and_capped(monkeypatch):
    monkeypatch.delenv("TRIAGE_STRICT_MODE", raising=False)

    decision = triage.classify(_model(description="  Pile   of\n garbage  " + "x" * 400))

    assert decision["description"].startswith("Pile of garbage")
    assert len(decision["description"]) <= 300


def test_unsure_report_lands_in_the_admin_queue(db):
    """A needs_review complaint is kept but not pushed at an officer."""
    from core import service
    from core.seed import ensure_seed

    ensure_seed(db)
    complaint = service.create_complaint(
        db, citizen_chat_id="citizen-9", description="Something looks broken",
        category_label="Sanitation", needs_review=True)

    assert complaint.status == "NEEDS_REVIEW"
    assert complaint.assigned_officer_id is None
    assert complaint.category_id is not None        # the guess is still recorded
