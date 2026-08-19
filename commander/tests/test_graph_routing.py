from commander.nodes import route_after_approval, route_after_investigator


def _state(**overrides):
    base = {"investigation_confidence": 0.0, "investigation_iteration": 0, "approval_status": "pending"}
    base.update(overrides)
    return base


def test_route_after_investigator_loops_when_low_confidence_and_iterations_remain():
    assert route_after_investigator(_state(investigation_confidence=0.3, investigation_iteration=1)) == "loop"


def test_route_after_investigator_done_when_confident():
    assert route_after_investigator(_state(investigation_confidence=0.8, investigation_iteration=1)) == "done"


def test_route_after_investigator_done_when_max_iterations_reached_even_if_unconfident():
    assert route_after_investigator(_state(investigation_confidence=0.1, investigation_iteration=5)) == "done"


def test_route_after_approval_execute_when_approved():
    assert route_after_approval(_state(approval_status="approved")) == "execute"


def test_route_after_approval_escalate_when_rejected():
    assert route_after_approval(_state(approval_status="rejected")) == "escalate"
