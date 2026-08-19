"""IncidentState: the shared LangGraph state threaded through every node,
from the moment the detector fires through human approval and execution.
"""
import operator
import uuid
from datetime import datetime, timezone
from typing import Literal

from langgraph.graph.message import add_messages
from typing_extensions import Annotated, NotRequired, TypedDict


class IncidentState(TypedDict):
    # seeded by the detector loop when an incident fires
    incident_id: str
    service: str
    fired_at: str
    anomaly_score: float
    metrics_window: dict

    # Triage
    severity: NotRequired[Literal["low", "medium", "high"]]
    triage_rationale: NotRequired[str]

    # Investigator (cyclic ReAct loop). `messages` is the actual tool-calling
    # conversation the LLM sees each pass (only the investigator reads/writes
    # this — triage/mitigator are single-shot calls built from plain fields
    # below, they don't need shared history). `investigation_notes` is a
    # human-readable derived summary, useful for the CLI approval prompt and
    # later for Scribe's postmortems — not what the LLM reasons over directly.
    messages: Annotated[list, add_messages]
    investigation_notes: Annotated[list[str], operator.add]
    tool_calls_made: Annotated[list[dict], operator.add]
    investigation_iteration: int
    investigation_confidence: float
    diagnosis: NotRequired[str]
    evidence: NotRequired[dict]

    # Mitigator
    proposed_action: NotRequired[dict]

    # human approval (interrupt)
    approval_status: Literal["pending", "approved", "rejected"]
    approval_reason: NotRequired[str]

    # execution outcome
    action_result: NotRequired[dict]

    # Root-Cause: signature extracted from the diagnosis + top-k candidate files
    # from the trained file-relevance predictor ③. is_code_fault gates the
    # code-fix subgraph — infra faults (container_kill, latency) skip it.
    error_signature: NotRequired[str]
    candidate_files: NotRequired[list[dict]]  # [{path, score, rank}, ...]
    is_code_fault: NotRequired[bool]

    # Fix (Reflexion loop, bounded to N=3). fix_attempts accumulates across
    # iterations so Scribe can quote the loop history in the postmortem.
    fix_attempts: Annotated[list[dict], operator.add]
    fix_iteration: int
    fix_status: NotRequired[Literal["healed", "escalated", "pending"]]

    # Scribe: the postmortem markdown + PR result (from repo-mcp create_pr).
    postmortem: NotRequired[str]
    postmortem_path: NotRequired[str]
    pr_result: NotRequired[dict]

    final_status: NotRequired[Literal["mitigated", "healed", "escalated", "failed"]]


def build_initial_state(service: str, anomaly_score: float, metrics_window: dict) -> IncidentState:
    return IncidentState(
        incident_id=str(uuid.uuid4()),
        service=service,
        fired_at=datetime.now(timezone.utc).isoformat(),
        anomaly_score=anomaly_score,
        metrics_window=metrics_window,
        messages=[],
        investigation_notes=[],
        tool_calls_made=[],
        investigation_iteration=0,
        investigation_confidence=0.0,
        approval_status="pending",
        fix_attempts=[],
        fix_iteration=0,
    )
