from xnch_llm.daemon.state import ModelState, ModelStatus, StateStore


def test_roundtrip(tmp_path):
    store = StateStore(tmp_path / "state.db")
    store.init_schema()
    store.set_model_status(
        ModelStatus(name="ornith", state=ModelState.RUNNING, pid=123, port=8080, ctx=8192)
    )
    assert store.get_model_status()["ornith"].state == ModelState.RUNNING
    store.set_active_stack(2)
    assert store.get_active_stack() == 2
    event_id = store.add_event("stack_activated", detail={"stack": 2})
    assert store.events(since=0)[-1].id == event_id


def test_sessions(tmp_path):
    store = StateStore(tmp_path / "state.db")
    store.init_schema()
    sid = store.create_session("hello")
    store.add_message(sid, "user", "hi")
    session = store.get_session(sid)
    assert session is not None and session.messages[0].content == "hi"


def test_reconcile_marks_dead_pids_unknown(tmp_path):
    store = StateStore(tmp_path / "state.db")
    store.init_schema()
    store.set_model_status(
        ModelStatus(name="ornith", state=ModelState.RUNNING, pid=999, port=8080, ctx=1)
    )
    store.reconcile(live_pids=set())
    assert store.get_model_status()["ornith"].state == ModelState.UNKNOWN
