"""Regression tests: `mem0 import` must not crash on non-dict list items.

See issue: the import loop called ``item.get(...)`` on every entry of the JSON
file. A JSON file whose top-level list contains plain strings, numbers, or
nulls raised an uncaught ``AttributeError: 'str' object has no attribute
'get'``, aborting the whole import with a traceback instead of skipping the
malformed entries.
"""

from __future__ import annotations

import io
import json
from unittest.mock import patch

import pytest
from rich.console import Console

from mem0_cli.commands.utils import cmd_import


def _run_import(mock_backend, tmp_path, data, *, output=None):
    """Write *data* to a temp JSON file and run cmd_import with captured consoles."""
    file_path = tmp_path / "import.json"
    file_path.write_text(json.dumps(data))
    console = Console(file=io.StringIO())
    err_console = Console(file=io.StringIO(), stderr=True)
    with (
        patch("mem0_cli.commands.utils.console", console),
        patch("mem0_cli.commands.utils.err_console", err_console),
    ):
        kwargs = {"output": output} if output else {}
        cmd_import(mock_backend, str(file_path), user_id="alice", agent_id=None, **kwargs)
    return console.file.getvalue(), err_console.file.getvalue()


@pytest.mark.parametrize("bad_item", ["plain string", 42, None, True])
def test_import_skips_non_dict_items(mock_backend, tmp_path, bad_item):
    mock_backend.add.reset_mock()
    _out, _err = _run_import(mock_backend, tmp_path, [bad_item, {"memory": "valid memory"}])
    # Only the well-formed dict entry reaches the backend; no crash.
    assert mock_backend.add.call_count == 1
    assert mock_backend.add.call_args.kwargs.get("content") == "valid memory"


def test_import_all_non_dict_items_reports_failure(mock_backend, tmp_path):
    mock_backend.add.reset_mock()
    _out, _err = _run_import(mock_backend, tmp_path, ["a", "b"])
    assert mock_backend.add.call_count == 0


def test_import_mixed_items_json_output_counts_failures(mock_backend, tmp_path):
    mock_backend.add.reset_mock()
    out, _err = _run_import(mock_backend, tmp_path, ["bad", {"memory": "good"}], output="json")
    envelope = json.loads(out)
    assert envelope["data"]["added"] == 1
    assert envelope["data"]["failed"] == 1
