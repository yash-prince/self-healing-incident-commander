"""The invoke/interrupt/stdin-prompt/resume loop for a single incident."""
from langgraph.types import Command

from commander.state import IncidentState


async def run_incident(graph, initial_state: IncidentState) -> dict:
    config = {"configurable": {"thread_id": initial_state["incident_id"]}}
    print(f"\n=== Incident {initial_state['incident_id']} on "
          f"{initial_state['service']} (anomaly_score={initial_state['anomaly_score']:.3f}) ===")

    result = await graph.ainvoke(initial_state, config)
    while "__interrupt__" in result:
        payload = result["__interrupt__"][0].value
        print(f"\n[APPROVAL NEEDED] service={payload['service']}")
        print(f"Diagnosis: {payload['diagnosis']}")
        print(f"Proposed action: {payload['proposed_action']}")
        answer = input("Approve? [y/N]: ").strip().lower()
        reason = input("Reason (optional): ").strip()
        resume = {"approved": answer == "y", "reason": reason}
        result = await graph.ainvoke(Command(resume=resume), config)

    print(f"=== Incident {initial_state['incident_id']} final status: "
          f"{result.get('final_status', 'unknown')} ===\n")
    return result
