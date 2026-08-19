from rag.ingest import load_runbook_documents


def test_loads_all_three_runbooks_with_correct_fault_type_metadata():
    docs = load_runbook_documents()
    by_stem = {d.metadata["source_path"].split("/")[-1]: d for d in docs}

    assert set(by_stem) == {"container_kill.md", "latency.md", "unclassified.md"}
    assert by_stem["container_kill.md"].metadata["fault_type"] == "container_kill"
    assert by_stem["latency.md"].metadata["fault_type"] == "latency"
    assert by_stem["unclassified.md"].metadata["fault_type"] is None
    for d in docs:
        assert d.metadata["doc_type"] == "runbook"
        assert len(d.page_content) > 0
