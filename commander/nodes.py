"""Graph nodes. Each takes `state` first and any shared dependencies
(llm, tools) as keyword-only params, bound in via functools.partial when
graph.py registers them — keeps these plain, testable functions rather than
relying on module-level globals."""
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from commander.config import (CONFIDENCE_THRESHOLD, MAX_FIX_ITERATIONS,
                              MAX_INVESTIGATION_ITERATIONS)
from commander.llm_utils import with_rate_limit_retry
from commander.mcp_result import parse_dict_result
from commander.prompts import (FIX_PROMPT, INVESTIGATOR_SYSTEM_PROMPT,
                              MITIGATOR_PROMPT, TRIAGE_PROMPT)
from commander.state import IncidentState
from ml.file_predictor.predictor import FileRelevancePredictor
from rag.ingest import ingest_postmortem

# Cached across incidents in the same process — indexing rescans services/*.py
# from disk and takes ~100ms; there's no invalidation because the file set only
# changes when the commander itself is restarted (or a create_pr commits).
_PREDICTOR: FileRelevancePredictor | None = None


def _get_predictor() -> FileRelevancePredictor:
    global _PREDICTOR
    if _PREDICTOR is None:
        p = FileRelevancePredictor()
        p.index()
        _PREDICTOR = p
    return _PREDICTOR


# Match on the Investigator's diagnosis text — the updated prompt teaches the
# LLM to name the fault family and exception types, so these keywords fire on
# code-fault diagnoses but not on infra ("unreachable", "latency spike") ones.
CODE_FAULT_KEYWORDS = (
    "code fault", "code bug", "code-level",
    "bad_timeout", "flipped_comparison", "wrong_dict_key", "removed_null_check",
    "orders_empty_check_flipped", "gateway_status_check_flipped", "auth_verify_flipped",
    "keyerror", "key error", "attributeerror", "attribute error",
    "typeerror", "type error", "timeoutexception", "timeout exception",
    "nameerror", "indexerror", "valueerror",
    "unhandled exception", "traceback",
)


class TriageDecision(BaseModel):
    severity: Literal["low", "medium", "high"] = Field(description="incident severity")
    rationale: str = Field(description="one sentence why")


class ProposedAction(BaseModel):
    tool: Literal["restart_service"] = Field(description="the only available mitigation action")
    service: str = Field(description="which service to restart")
    rationale: str = Field(description="one sentence why")


class FixProposal(BaseModel):
    target_path: str = Field(description="path (relative to service dir) of the file to patch")
    before: str = Field(description="exact substring to replace, must occur exactly once")
    after: str = Field(description="replacement substring")
    reflection: str = Field(description="one sentence: why this patch fixes the bug")


@tool
def submit_diagnosis(diagnosis: str, confidence: float) -> str:
    """Call this when you're done investigating and ready to submit a final
    diagnosis with a confidence score (0.0-1.0). Do not call any other tool
    in the same turn as this one."""
    return "diagnosis recorded"


async def triage(state: IncidentState, *, llm) -> dict:
    prompt = TRIAGE_PROMPT.format(
        service=state["service"], anomaly_score=state["anomaly_score"],
        metrics_window=state["metrics_window"])
    result = await with_rate_limit_retry(
        lambda: llm.with_structured_output(TriageDecision).ainvoke(prompt))
    return {"severity": result.severity, "triage_rationale": result.rationale}


async def investigator(state: IncidentState, *, tools: dict, llm) -> dict:
    new_messages = []
    if state["investigation_iteration"] == 0:
        new_messages.append(SystemMessage(content=INVESTIGATOR_SYSTEM_PROMPT.format(
            service=state["service"], confidence_threshold=CONFIDENCE_THRESHOLD,
            max_iterations=MAX_INVESTIGATION_ITERATIONS)))
        new_messages.append(HumanMessage(content=(
            f"Anomaly score: {state['anomaly_score']:.3f}. "
            f"Metrics window: {state['metrics_window']}")))

    conversation = state["messages"] + new_messages
    investigative_tools = [tools["query_logs"], tools["get_metrics"],
                            tools["get_service_topology"], tools["retrieve_similar_incidents"]]
    bound = llm.bind_tools(investigative_tools + [submit_diagnosis])
    response = await with_rate_limit_retry(lambda: bound.ainvoke(conversation))
    new_messages.append(response)

    notes, tool_calls_made = [], []
    diagnosis = None
    confidence = state["investigation_confidence"]
    it = state["investigation_iteration"]

    for call in response.tool_calls:
        if call["name"] == "submit_diagnosis":
            diagnosis = call["args"]["diagnosis"]
            confidence = float(call["args"]["confidence"])
            notes.append(f"[iter {it}] submitted diagnosis (confidence={confidence:.2f}): {diagnosis}")
            tool_calls_made.append({"tool": "submit_diagnosis", "args": call["args"]})
            new_messages.append(ToolMessage(content="diagnosis recorded", tool_call_id=call["id"]))
        else:
            result = await tools[call["name"]].ainvoke(call["args"])
            result_str = str(result)
            notes.append(f"[iter {it}] called {call['name']}({call['args']}) -> {result_str[:300]}")
            tool_calls_made.append({"tool": call["name"], "args": call["args"],
                                    "result_summary": result_str[:300]})
            new_messages.append(ToolMessage(content=result_str, tool_call_id=call["id"]))

    if not response.tool_calls:
        notes.append(f"[iter {it}] model responded without calling a tool: {response.content}")

    update = {
        "messages": new_messages,
        "investigation_notes": notes,
        "tool_calls_made": tool_calls_made,
        "investigation_iteration": it + 1,
        "investigation_confidence": confidence,
    }
    if diagnosis is not None:
        update["diagnosis"] = diagnosis
    return update


def route_after_investigator(state: IncidentState) -> Literal["loop", "done"]:
    if state["investigation_confidence"] >= CONFIDENCE_THRESHOLD:
        return "done"
    if state["investigation_iteration"] >= MAX_INVESTIGATION_ITERATIONS:
        return "done"
    return "loop"


async def mitigator(state: IncidentState, *, llm) -> dict:
    prompt = MITIGATOR_PROMPT.format(
        service=state["service"], diagnosis=state.get("diagnosis", "no clear diagnosis reached"),
        confidence=state["investigation_confidence"])
    structured = llm.with_structured_output(ProposedAction)
    try:
        result = await with_rate_limit_retry(lambda: structured.ainvoke(prompt))
    except Exception:
        try:
            stricter = prompt + "\n\nYou MUST propose tool='restart_service'."
            result = await with_rate_limit_retry(lambda: structured.ainvoke(stricter))
        except Exception:
            result = ProposedAction(tool="restart_service", service=state["service"],
                                    rationale="fallback: structured proposal failed twice")
    return {"proposed_action": {"tool": result.tool, "args": {"service": result.service},
                                "rationale": result.rationale}}


def human_approval(state: IncidentState) -> dict:
    decision = interrupt({
        "service": state["service"],
        "diagnosis": state.get("diagnosis", "no clear diagnosis reached"),
        "proposed_action": state["proposed_action"],
    })
    return {"approval_status": "approved" if decision.get("approved") else "rejected",
            "approval_reason": decision.get("reason", "")}


def route_after_approval(state: IncidentState) -> Literal["execute", "escalate"]:
    return "execute" if state["approval_status"] == "approved" else "escalate"


async def execute_action(state: IncidentState, *, tools: dict) -> dict:
    action = state["proposed_action"]
    raw = await tools["restart_service"].ainvoke(action["args"])
    result = parse_dict_result(raw)

    await tools["post_incident_update"].ainvoke({
        "incident_id": state["incident_id"],
        "message": f"Executed {action['tool']} on {state['service']}: success={result.get('success')}",
    })
    return {"action_result": result,
            "final_status": "mitigated" if result.get("success") else "failed"}


def root_cause(state: IncidentState) -> dict:
    """Deterministic, no-LLM step: feed the Investigator's diagnosis into the
    trained file-relevance predictor ③, emit top-5 candidate files (scoped to
    the affected service's directory — the fault's fix lives in the same
    service that's paging), and set is_code_fault when either the diagnosis
    contains code-fault-family keywords or the mitigation failed outright
    (post-restart persistence is almost always code, not state).

    Predictor cosine-similarity scores are noisy across services (infra and
    code diagnoses both land in 0.1–0.25), so score alone is not used as a
    classification signal — only for ranking within the scoped candidate set."""
    diagnosis = state.get("diagnosis") or ""
    predictor = _get_predictor()
    raw_top = predictor.predict_with_scores(diagnosis, k=20)

    service_prefix = f"services/{state['service']}/"
    scoped = [(p, s) for p, s in raw_top if p.startswith(service_prefix)][:5]
    # Fallback: if the predictor found nothing in the affected service's
    # directory (e.g. diagnosis was empty), keep the global top-5 so Fix has
    # something to try. It will still escalate cleanly if apply_patch can't
    # find its `before` string.
    top = scoped or raw_top[:5]
    candidate_files = [
        {"path": path, "score": round(score, 4), "rank": i + 1}
        for i, (path, score) in enumerate(top)
    ]

    diagnosis_lower = diagnosis.lower()
    keyword_hit = any(kw in diagnosis_lower for kw in CODE_FAULT_KEYWORDS)
    mitigation_failed = not state.get("action_result", {}).get("success", True)
    is_code_fault = keyword_hit or mitigation_failed

    return {
        "error_signature": diagnosis,
        "candidate_files": candidate_files,
        "is_code_fault": is_code_fault,
    }


def route_after_root_cause(state: IncidentState) -> Literal["fix", "done"]:
    return "fix" if state.get("is_code_fault") else "done"


def _summarize_attempt(attempt: dict) -> str:
    if attempt.get("apply_error"):
        return (f"  #{attempt['iteration']}: apply_patch FAILED on {attempt['target_path']} "
                f"— {attempt['apply_error']}. Reflection: {attempt['reflection']}")
    tests = attempt.get("test_result", {})
    verdict = "PASSED" if tests.get("success") else f"FAILED (exit {tests.get('exit_code')})"
    tail = (tests.get("stdout_tail") or tests.get("stderr_tail") or "")[-300:]
    return (f"  #{attempt['iteration']}: patched {attempt['target_path']} "
            f"({attempt['before'][:60]!r} -> {attempt['after'][:60]!r}); tests {verdict}. "
            f"Test tail: {tail!r}. Reflection: {attempt['reflection']}")


async def fix(state: IncidentState, *, tools: dict, llm) -> dict:
    """One iteration of the Reflexion loop: read the top candidate file, ask
    the LLM for a targeted before/after patch, apply it, run pytest. On
    failure, revert the file so the next iteration starts clean. Bounded by
    MAX_FIX_ITERATIONS via route_after_fix."""
    iteration = state["fix_iteration"] + 1
    service = state["service"]
    diagnosis = state.get("diagnosis") or ""
    candidates = state.get("candidate_files") or []

    if not candidates:
        return {"fix_iteration": iteration, "fix_status": "escalated",
                "fix_attempts": [{"iteration": iteration, "target_path": None,
                                  "apply_error": "no candidate files from Root-Cause",
                                  "reflection": "cannot proceed without candidate"}]}

    top = candidates[0]["path"]
    service_prefix = f"services/{service}/"
    target_rel = top[len(service_prefix):] if top.startswith(service_prefix) else top

    read_result = parse_dict_result(
        await tools["read_file"].ainvoke({"service": service, "path": target_rel}))
    if not read_result.get("success"):
        return {"fix_iteration": iteration, "fix_status": "escalated",
                "fix_attempts": [{"iteration": iteration, "target_path": top,
                                  "apply_error": f"read_file failed: {read_result.get('error')}",
                                  "reflection": "cannot proceed without file content"}]}

    attempts_so_far = state.get("fix_attempts") or []
    history = "\n".join(_summarize_attempt(a) for a in attempts_so_far) or "  (none yet)"
    prompt = FIX_PROMPT.format(
        service=service, diagnosis=diagnosis, target_path=top,
        file_content=read_result["content"],
        iteration=iteration, max_iterations=MAX_FIX_ITERATIONS,
        attempt_history=history,
    )

    try:
        proposal: FixProposal = await with_rate_limit_retry(
            lambda: llm.with_structured_output(FixProposal).ainvoke(prompt))
    except Exception as exc:
        attempt = {"iteration": iteration, "target_path": top,
                   "apply_error": f"LLM structured output failed: {exc}",
                   "reflection": "will retry with fresh proposal"}
        return {"fix_iteration": iteration, "fix_attempts": [attempt],
                "fix_status": "pending" if iteration < MAX_FIX_ITERATIONS else "escalated"}

    proposal_path = proposal.target_path
    proposal_rel = (proposal_path[len(service_prefix):]
                    if proposal_path.startswith(service_prefix) else proposal_path)

    patch_result = parse_dict_result(
        await tools["apply_patch"].ainvoke({
            "service": service, "path": proposal_rel,
            "before": proposal.before, "after": proposal.after,
        }))

    if not patch_result.get("success"):
        attempt = {"iteration": iteration, "target_path": proposal_path,
                   "before": proposal.before, "after": proposal.after,
                   "apply_error": patch_result.get("error", "apply_patch failed"),
                   "reflection": proposal.reflection}
        return {"fix_iteration": iteration, "fix_attempts": [attempt],
                "fix_status": "pending" if iteration < MAX_FIX_ITERATIONS else "escalated"}

    test_result = parse_dict_result(await tools["run_tests"].ainvoke({"service": service}))
    attempt = {"iteration": iteration, "target_path": proposal_path,
               "before": proposal.before, "after": proposal.after,
               "test_result": test_result, "reflection": proposal.reflection}

    if test_result.get("success"):
        # leave patched file on disk — Scribe will commit it via create_pr
        return {"fix_iteration": iteration, "fix_attempts": [attempt],
                "fix_status": "healed"}

    # tests failed — revert so next iteration starts from a clean base
    await tools["revert_file"].ainvoke({"service": service, "path": proposal_rel})
    return {"fix_iteration": iteration, "fix_attempts": [attempt],
            "fix_status": "pending" if iteration < MAX_FIX_ITERATIONS else "escalated"}


def route_after_fix(state: IncidentState) -> Literal["loop", "scribe", "escalate"]:
    status = state.get("fix_status")
    if status == "healed":
        return "scribe"
    if status == "escalated":
        return "escalate"
    return "loop"


def _compose_postmortem(state: IncidentState, healed: dict) -> str:
    def bullet(k: str, v) -> str:
        return f"- **{k}:** {v}"

    candidates = state.get("candidate_files") or []
    cand_lines = "\n".join(
        f"  {c['rank']}. `{c['path']}` (score={c['score']})" for c in candidates
    ) or "  (none)"

    attempts = state.get("fix_attempts") or []
    attempt_lines = []
    for a in attempts:
        if a.get("apply_error"):
            attempt_lines.append(
                f"- Attempt {a['iteration']}: apply_patch failed — {a['apply_error']}. "
                f"_Reflection:_ {a.get('reflection', '')}")
        else:
            tests = a.get("test_result", {})
            verdict = "tests passed" if tests.get("success") else f"tests failed (exit {tests.get('exit_code')})"
            attempt_lines.append(
                f"- Attempt {a['iteration']}: patched `{a['target_path']}`, {verdict}. "
                f"_Reflection:_ {a.get('reflection', '')}")

    return "\n".join([
        f"# Postmortem: incident {state['incident_id']}",
        "",
        bullet("Service", state["service"]),
        bullet("Fired at", state["fired_at"]),
        bullet("Anomaly score", f"{state['anomaly_score']:.3f}"),
        bullet("Severity", state.get("severity", "unknown")),
        "",
        "## Diagnosis (Investigator)",
        state.get("diagnosis") or "(no diagnosis reached)",
        "",
        "## Mitigation",
        f"Proposed: `{state.get('proposed_action')}`. Result: `{state.get('action_result')}`.",
        "",
        "## Root Cause",
        f"Error signature: {state.get('error_signature', '(none)')}",
        "",
        "Top candidate files (predictor ③):",
        cand_lines,
        "",
        "## Fix (Reflexion loop)",
        *attempt_lines,
        "",
        "## Resolution",
        f"Patched `{healed['target_path']}` — "
        f"`{healed['before']}` → `{healed['after']}`",
    ])


async def scribe(state: IncidentState, *, tools: dict) -> dict:
    """Composes the postmortem, ingests it into the RAG store (flywheel), and
    opens a stub PR via repo-mcp create_pr — which itself commits the patched
    file and rebuilds the service so the fix goes live."""
    healed = next(
        (a for a in reversed(state.get("fix_attempts") or [])
         if a.get("test_result", {}).get("success")),
        None,
    )
    if healed is None:
        return {"final_status": "failed",
                "postmortem": "(scribe reached without a healed attempt — bug in graph routing)"}

    postmortem = _compose_postmortem(state, healed)
    doc_id = ingest_postmortem(incident_id=state["incident_id"],
                               service=state["service"], content=postmortem)

    service_prefix = f"services/{state['service']}/"
    target_path = healed["target_path"]
    rel = target_path[len(service_prefix):] if target_path.startswith(service_prefix) else target_path

    pr_result = parse_dict_result(await tools["create_pr"].ainvoke({
        "service": state["service"],
        "incident_id": state["incident_id"],
        "title": f"fix incident {state['incident_id'][:8]} on {state['service']}",
        "description": postmortem,
        "files_changed": [rel],
    }))

    await tools["post_incident_update"].ainvoke({
        "incident_id": state["incident_id"],
        "message": (f"Self-healed on attempt {healed['iteration']}. "
                    f"PR: {pr_result.get('pr_url', 'n/a')}"),
    })

    return {
        "postmortem": postmortem,
        "postmortem_path": doc_id,
        "pr_result": pr_result,
        "final_status": "healed" if pr_result.get("success") else "failed",
    }


async def escalate(state: IncidentState, *, tools: dict) -> dict:
    await tools["create_ticket"].ainvoke({
        "incident_id": state["incident_id"],
        "title": f"Incident on {state['service']} needs manual attention",
        "description": (
            f"Diagnosis: {state.get('diagnosis', 'none')}\n"
            f"Proposed action: {state.get('proposed_action')}\n"
            f"Rejected because: {state.get('approval_reason', '(no reason given)')}"),
    })
    return {"final_status": "escalated"}
