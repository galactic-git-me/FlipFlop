from app.services.playbook_service import _FIT_VERDICTS
from app.services.studio_fit import evaluate_playbook_fit


def test_every_publication_severity_has_a_verdict_when_psu_facts_are_missing():
    checks = evaluate_playbook_fit({}, {})
    publication = [check for check in checks if check['stage'] == 'publication']

    assert any(check['severity'] == 'warning' for check in publication)
    assert all(check['severity'] in _FIT_VERDICTS for check in publication)
    assert _FIT_VERDICTS['warning'] == 'insufficient_evidence'
