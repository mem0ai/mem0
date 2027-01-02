"""Regression tests for #8077: paused flush and pending-handoff cleanup."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import flush_worker  # noqa: E402
from memory_core import EvidenceStore, resolve_repo  # noqa: E402


def test_flush_worker_defers_when_paused(tmp_path, monkeypatch):
    monkeypatch.setenv("MEM0_CODE_DATA_DIR", str(tmp_path))
    store = EvidenceStore()
    store.set_setting("paused", "true")
    store.close()

    handoff = tmp_path / "pending" / "handoff.json"
    handoff.parent.mkdir(parents=True, exist_ok=True)
    handoff.write_text(
        json.dumps(
            {
                "hook_input": {"session_id": "s1", "cwd": str(tmp_path)},
                "reason": "stop",
            }
        ),
        encoding="utf-8",
    )

    checked = []
    monkeypatch.setattr(
        flush_worker,
        "checkpoint_session",
        lambda *args, **kwargs: checked.append(args)
        or {"status": "semantic-succeeded"},
    )
    monkeypatch.setattr(sys, "argv", ["flush_worker.py", str(handoff)])

    assert flush_worker.main() == 0
    assert checked == []
    assert handoff.exists(), "paused handoff must stay queued for a later flush"


def test_forget_local_repo_removes_matching_pending_handoffs(tmp_path, monkeypatch):
    monkeypatch.setenv("MEM0_CODE_DATA_DIR", str(tmp_path))
    store = EvidenceStore()
    identity = resolve_repo(str(tmp_path)).identity

    pending = tmp_path / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    same_json = pending / "same.json"
    same_running = pending / "same.running"
    other_json = pending / "other.json"
    payload = json.dumps(
        {"hook_input": {"session_id": "s1", "cwd": str(tmp_path)}}
    )
    same_json.write_text(payload, encoding="utf-8")
    same_running.write_text(payload, encoding="utf-8")
    other_json.write_text(
        json.dumps(
            {
                "hook_input": {
                    "session_id": "s2",
                    "cwd": str(tmp_path / "other-project"),
                }
            }
        ),
        encoding="utf-8",
    )

    try:
        removed = store.forget_local_repo(identity)
        assert removed.get("pending") == 2
        assert not same_json.exists()
        assert not same_running.exists()
        assert other_json.exists(), "unrelated repo handoffs must be preserved"
    finally:
        store.close()
