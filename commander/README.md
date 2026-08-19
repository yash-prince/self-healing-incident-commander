# Commander

The LangGraph multi-agent loop: Triage → Investigator (cyclic ReAct) →
Mitigator → human-approval `interrupt()` → `execute_action` or `escalate`.
Three of the project's six total agents (Triage/Investigator/Mitigator);
`human_approval`/`execute_action`/`escalate` are plumbing around Mitigator's
proposal, not additional agents.

## Running it

```bash
source .env                          # needs GOOGLE_API_KEY
docker compose up -d --build         # traffic + collector must be live
python -m rag.ingest                 # one-time (or after editing runbooks)
python -m commander.main             # starts the detector loop, foreground
```

In another terminal, inject a real fault to see it flow end-to-end:
```bash
python -m injector latency --service payment --ms 3000 --duration 30
```
Watch the commander's terminal: it detects, investigates (printing tool
calls as it goes), proposes a mitigation, and pauses for your approval.

## Architecture

- `state.py` — `IncidentState`, the shared graph state.
- `graph.py` — wires the 6 nodes (`nodes.py`) into the compiled graph.
- `detector.py` — polls `metrics` every 10s, scores with the trained
  IsolationForest models (`ml/models/anomaly/`), fires an incident on the
  graph when one anomalous window clears its per-service cooldown.
- `mcp_client.py` — launches the 3 MCP servers as stdio subprocesses once,
  at startup (not per-incident).
- `tools_rag.py` — wraps `rag/retriever.py` as a plain LangChain tool
  (in-process, not MCP — see that module's docstring for why).
- `cli.py` — the invoke → interrupt → stdin prompt → resume loop.
- `mcp_result.py` — parses MCP's content-block wire format back into plain
  Python dicts/lists.

## Limitations

- **Single incident at a time.** The detector loop blocks on
  `run_incident()` while a human approval is pending — there's no queue, so
  a second service anomalying while one incident is being handled gets
  logged and dropped (`"skipping concurrent incident on <svc>"`), not
  buffered. Matches this phase's checkpoint scope ("complete incident
  commander, presentable from here"); a real multi-incident queue is future
  work.
- **In-memory checkpointer.** Approval state doesn't survive a commander
  restart mid-incident — acceptable since there's no dashboard yet and the
  whole approve/resume cycle happens inside one foreground process.
- **Free-tier Gemini rate limits are real.** `gemini-2.0-flash` hit a 429
  during development; `gemini-flash-latest` (the default) worked reliably,
  but a full investigation (up to 5 LLM calls) plus triage/mitigator calls
  per incident can add up under a tight quota.
