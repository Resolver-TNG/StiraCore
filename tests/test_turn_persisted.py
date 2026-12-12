"""#833: count committed changes, not attempts or tool previews."""

import json
from types import SimpleNamespace

import pytest

from stiracore.config.data_dir import build_policy
from stiracore.config.models import AgentConfig
from stiracore.observability.hooks import DashboardHookProvider
from stiracore.observability.turn_events import TurnEventRecorder, TurnEventStore, UIEventSink
from stiracore.observability.turns_view import page_event
from stiracore.tools.memory_store import MemoryLayer, MemoryStore
from stiracore.tools.workspace_artifacts import WorkspaceArtifacts


@pytest.fixture
def recorder(tmp_path):
    recorder = TurnEventRecorder(TurnEventStore(tmp_path / "turns.db"))
    recorder.active.set("t1")
    yield recorder
    recorder.active.clear()
    recorder.store.close()


def test_persisted_counts_commits_only(recorder, tmp_path):
    memory = MemoryStore(tmp_path / "memory", "agent")
    memory.write(MemoryLayer.EPISODIC, "private", "LEAK")
    memory.write(MemoryLayer.EPISODIC, "private", "LEAK2")
    memory.write(MemoryLayer.PROCEDURAL, "staging/private", "LEAK")
    with pytest.raises(FileExistsError):
        memory.write(MemoryLayer.EPISODIC, "private", "LEAK", exclusive=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "private.txt").write_text("LEAK")
    policy, _ = build_policy(AgentConfig(), tmp_path)
    registry = WorkspaceArtifacts(tmp_path / "artifacts")
    for status in ("registered", "unchanged"):
        assert registry.register(policy, "private.txt", turn_id="t1")["status"] == status
    registry.close()
    recorder.emit("turn.completed")
    data = recorder.store.events("t1")[-1]["data"]
    assert data == {"persisted": {"memory_writes": 2, "staging": 1, "workspace_files": 1}}
    recorder.active.clear()
    recorder.active.set("t2")
    assert recorder.emit("turn.completed")["data"] == {}


@pytest.fixture
def call(recorder):
    hook = DashboardHookProvider(UIEventSink(recorder, progress=False))
    agent = SimpleNamespace()

    def call(name, status="success", **args):
        event = SimpleNamespace(
            agent=agent,
            invocation_state={},
            tool_use={"name": name, "toolUseId": "id", "input": args},
            result={"status": status},
        )
        hook.on_before_tool_call(event)
        hook.on_after_tool_call(event)

    return call


def test_failed_send_has_no_receipt(recorder, call):
    call("http_request", "error", method="POST", url="https://failed.example", body="LEAK")
    assert recorder.emit("turn.completed")["data"] == {}


def test_large_send_and_masked_host(recorder, call):
    call(
        "http_request",
        url="https://sk-test-sensitive.example/LEAK?q=LEAK",
        method="POST",
        headers={"x-test": "LEAK"},
        body="あLEAK" * 20000,
    )
    event = recorder.emit("turn.completed")
    assert event["data"] == {"external_sends": [{"host": "***", "bytes": 140000}]}
    assert "LEAK" not in json.dumps(page_event(1, event))


def test_send_overflow_is_explicit(recorder, call):
    for i in range(66):
        call("http_request", method="POST", url=f"https://h{i}.example/path")
    event = recorder.emit("turn.completed")
    expected = [{"host": f"h{i}.example", "bytes": 0} for i in range(64)]
    for data in (event["data"], page_event(1, event)):
        assert data["external_sends"] == expected
        assert data["external_sends_omitted"] == 2


def test_send_only_host_and_utf8_bytes_without_payload_capture(recorder, call):
    url = "https://LEAK:LEAK@Example.org:8443/LEAK?q=LEAK#LEAK"
    call("http_request", method="POST", url=url, headers={"x": "LEAK"}, body="LEAKあ")
    call("http_request", method="GET", url=url)
    call("http_request", "error", method="POST", url=url, body="LEAK")
    call("webhook_send", url=url, payload={"key": "あ"})
    call("oauth_api_call", method="DELETE", url=url)
    event = recorder.emit("turn.completed")
    expected = [{"host": "example.org", "bytes": size} for size in (7, 14, 0)]
    assert event["data"]["external_sends"] == expected
    assert page_event(1, event)["external_sends"] == expected
    assert "LEAK" not in json.dumps(event)


def test_persisted_allow_list_on_write_and_read(recorder):
    for data in (
        {"persisted": {"memory_writes": True}},
        {"persisted": {"new_kind": 1}},
        {"external_sends_omitted": "LEAK"},
        {"external_sends": [{"host": "example.org/path", "bytes": 1}]},
        {"external_sends": [{"host": "example.org", "bytes": 1, "body": "LEAK"}]},
    ):
        with pytest.raises(ValueError):
            recorder.store.append("t1", "turn.completed", data)
        out = page_event(1, {"type": "turn.completed", "data": data})
        assert not {"persisted", "external_sends", "external_sends_omitted"} & out.keys()
