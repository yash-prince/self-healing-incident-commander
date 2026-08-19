from commander.state import build_initial_state


def test_build_initial_state_defaults():
    window = {"window_start": "2026-01-01T00:00:00Z", "request_count": 5}
    state = build_initial_state("payment", 0.42, window)

    assert state["service"] == "payment"
    assert state["anomaly_score"] == 0.42
    assert state["metrics_window"] == window
    assert state["messages"] == []
    assert state["investigation_notes"] == []
    assert state["tool_calls_made"] == []
    assert state["investigation_iteration"] == 0
    assert state["investigation_confidence"] == 0.0
    assert state["approval_status"] == "pending"
    assert state["incident_id"]  # non-empty uuid string
    assert state["fired_at"]     # non-empty iso timestamp


def test_each_call_gets_a_distinct_incident_id():
    a = build_initial_state("orders", 0.1, {})
    b = build_initial_state("orders", 0.1, {})
    assert a["incident_id"] != b["incident_id"]
