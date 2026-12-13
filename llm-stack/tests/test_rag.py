from xnch_llm.daemon.rag import assemble_rag_messages


def test_empty_chunks_leave_messages_untouched():
    messages = [{"role": "user", "content": "hi"}]
    assert assemble_rag_messages(messages, []) == messages


def test_chunks_prepended_as_system_message():
    messages = [{"role": "user", "content": "what is x?"}]
    chunks = [
        {"source_path": "/docs/a.md", "content": "x is a thing"},
        {"source_path": "/docs/b.md", "content": "x is also y"},
    ]
    out = assemble_rag_messages(messages, chunks)
    assert out[0]["role"] == "system"
    assert "[1] source: /docs/a.md" in out[0]["content"]
    assert "[2] source: /docs/b.md" in out[0]["content"]
    assert out[1:] == messages


def test_truncates_to_budget():
    chunks = [{"source_path": f"/doc{i}", "content": "z" * 5000} for i in range(3)]
    out = assemble_rag_messages([{"role": "user", "content": "q"}], chunks, max_chars=1000)
    assert len(out[0]["content"]) < 1200


def test_ragd_path_key_is_used_as_source():
    chunks = [{"path": "/docs/a.md", "content": "x", "score": 0.5}]
    out = assemble_rag_messages([{"role": "user", "content": "q"}], chunks)
    assert "[1] source: /docs/a.md" in out[0]["content"]
