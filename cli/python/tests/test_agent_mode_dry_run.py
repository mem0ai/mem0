"""Regression tests: dry-run output must not be silently suppressed in agent mode.

See issue: in agent mode, `mem0 delete --dry-run` and `mem0 delete-all --dry-run`
printed nothing on stdout and exited 0, because their dry-run branches relied on
``print_info``/``format_single_memory``, both of which are suppressed (or fall
through to a human-facing panel) when ``is_agent_mode()`` is true.
"""

from __future__ import annotations

import json

from mem0_cli.commands.memory import cmd_delete, cmd_delete_all
from mem0_cli.state import set_agent_mode


def test_delete_dry_run_agent_mode_emits_envelope(capsys, mock_backend):
    set_agent_mode(True)
    try:
        mock_backend.get.return_value = {"id": "abc-123", "memory": "User prefers dark mode"}
        cmd_delete(
            mock_backend,
            "abc-123",
            dry_run=True,
            force=False,
            delete_linked=False,
            output="text",
        )
        out = capsys.readouterr().out
        assert out.strip(), "agent-mode dry-run must print something on stdout"
        envelope = json.loads(out)
        assert envelope["command"] == "delete"
        assert envelope["data"]["dry_run"] is True
    finally:
        set_agent_mode(False)


def test_delete_all_dry_run_agent_mode_emits_envelope(capsys, mock_backend):
    set_agent_mode(True)
    try:
        mock_backend.list_memories.return_value = [
            {"id": "m1", "memory": "a"},
            {"id": "m2", "memory": "b"},
        ]
        cmd_delete_all(
            mock_backend,
            force=True,
            dry_run=True,
            all_=False,
            user_id="alice",
            agent_id=None,
            app_id=None,
            run_id=None,
            output="text",
        )
        out = capsys.readouterr().out
        assert out.strip(), "agent-mode dry-run must print something on stdout"
        envelope = json.loads(out)
        assert envelope["command"] == "delete-all"
        assert envelope["data"]["dry_run"] is True
        assert envelope["count"] == 2
    finally:
        set_agent_mode(False)


def test_entity_delete_dry_run_agent_mode_emits_envelope(capsys, mock_backend):
    from mem0_cli.commands.entities import cmd_entities_delete

    set_agent_mode(True)
    try:
        cmd_entities_delete(
            mock_backend,
            user_id="alice",
            agent_id=None,
            app_id=None,
            run_id=None,
            force=True,
            dry_run=True,
            output="text",
        )
        out = capsys.readouterr().out
        assert out.strip(), "agent-mode dry-run must print something on stdout"
        envelope = json.loads(out)
        assert envelope["command"] == "entity delete"
        assert envelope["data"]["dry_run"] is True
        assert envelope["scope"] == {"user_id": "alice"}
    finally:
        set_agent_mode(False)
