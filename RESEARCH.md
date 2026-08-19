## 3. RESEARCH GROUNDING MAP (no blind features)

Every component must cite its lineage in README "Related Work". Verify arXiv IDs
by title search before citing.

| Component | Grounding | Reference |
|---|---|---|
| Anomaly detector ① | Isolation Forest (Liu, Ting, Zhou, ICDM 2008); LSTM-AE from log-anomaly literature | Survey: arxiv.org/abs/2207.03820 |
| Eval methodology for ① | Evaluation pitfalls: data grouping, class imbalance, early detection | "How Far Are We?": arxiv.org/abs/2202.04301 |
| Log classifier ② | DeepLog (Du et al., CCS 2017) for sequence modeling; TF-IDF baseline standard in same literature | search "DeepLog CCS 2017" |
| File predictor ③ | IR-based fault localization; BugLocator (Zhou et al., ICSE 2012) canonical baseline; LLM-enhanced IRFL | arxiv.org/pdf/2412.03754 |
| Investigator loop | ReAct (Yao et al., 2022, arXiv 2210.03629); domain instantiation: Microsoft LLM-RCA agents | arxiv.org/abs/2403.04123 |
| Fix agent loop | Reflexion (Shinn et al., 2023, arXiv 2303.11366); Agentless localize-then-repair pipeline (arXiv 2407.01489) validates predictor->fix split | verify by title |
| Multi-agent design (6 agents, no org-chart roles) | Anthropic "Building Effective Agents" — minimal-agent principle, workflows vs agents | anthropic.com/research/building-effective-agents |
| Agent roles | Google SRE incident management protocol (Incident Commander, roles, blameless postmortems) | sre.google/sre-book/managing-incidents/ + sre.google/workbook/incident-response/ |
| Fault injector | Chaos engineering: steady state, hypothesis, blast radius (Basiri et al., IEEE Software 2016) | + cloud.google.com/blog/products/devops-sre/getting-started-with-chaos-engineering |
| RAG over postmortems | Active research line: RAG-based incident resolution | index: github.com/Jun-jie-Huang/awesome-LLM-AIOps |
| TOON compression | Own empirical result: 1-2% savings on text-heavy payloads vs expected 40%+ on tabular — measure and report both | original experiment |

### Research rules
- BASELINE BEFORE FANCY: implement + report the simple published baseline first
  (Isolation Forest before LSTM-AE; TF-IDF before neural; BM25 before trained ③).
- Metrics defined BEFORE building each model:
  ① precision/recall on fault windows + time-to-detect
  ② precision/recall on incident-relevant log lines
  ③ recall@k (k=5,10) on held-out faults
  system: MTTR with agents vs manual baseline
- README must include Related Work section AND Limitations section
  (environment-specific models, small fault taxonomy, synthetic traffic).
- Fault library documented as a formal fault taxonomy table (infra vs code,
  expected signature each).

