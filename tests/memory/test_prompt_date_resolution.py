"""Regression tests for #8494: legacy extraction prompts must resolve the date at call time."""

import re
from datetime import date

from mem0.configs import prompts as prompt_config
from mem0.memory.utils import (
    get_fact_retrieval_messages,
    get_fact_retrieval_messages_legacy,
)

DATE_RE = re.compile(r"Today's date is (\d{4}-\d{2}-\d{2})\.")


class _FakeClock:
    """Stand-in for the module's datetime import with a controllable wall clock."""

    def __init__(self, value):
        self.value = date.fromisoformat(value)

    def now(self, tz=None):
        day = self.value

        class _Now:
            def strftime(self, fmt):
                return day.strftime(fmt)

            def date(self):
                return day

        return _Now()


def _dates_in(text):
    return DATE_RE.findall(text)


def test_user_prompt_uses_call_time_date(monkeypatch):
    monkeypatch.setattr(prompt_config, "datetime", _FakeClock("2026-03-05"))
    system, _ = get_fact_retrieval_messages("Tomorrow I fly to Oslo.")
    assert _dates_in(system) == ["2026-03-05"]


def test_agent_prompt_uses_call_time_date(monkeypatch):
    monkeypatch.setattr(prompt_config, "datetime", _FakeClock("2026-03-05"))
    system, _ = get_fact_retrieval_messages("Tomorrow I fly to Oslo.", is_agent_memory=True)
    assert _dates_in(system) == ["2026-03-05"]


def test_legacy_prompt_uses_call_time_date(monkeypatch):
    monkeypatch.setattr(prompt_config, "datetime", _FakeClock("2026-03-05"))
    system, _ = get_fact_retrieval_messages_legacy("Tomorrow I fly to Oslo.")
    assert _dates_in(system) == ["2026-03-05"]


def test_date_updates_after_midnight_without_reimport(monkeypatch):
    monkeypatch.setattr(prompt_config, "datetime", _FakeClock("2026-03-05"))
    before, _ = get_fact_retrieval_messages("See you tomorrow")
    monkeypatch.setattr(prompt_config, "datetime", _FakeClock("2026-03-06"))
    after, _ = get_fact_retrieval_messages("See you tomorrow")
    assert _dates_in(before)[0] == "2026-03-05"
    assert _dates_in(after)[0] == "2026-03-06"
    assert before != after


def test_explicit_current_date_is_respected():
    getter = getattr(prompt_config, "get_user_memory_extraction_prompt", None)
    assert getter is not None
    text = getter(current_date="2027-12-31")
    assert _dates_in(text) == ["2027-12-31"]


def test_module_level_constants_keep_real_date_and_json_examples():
    for name in (
        "FACT_RETRIEVAL_PROMPT",
        "USER_MEMORY_EXTRACTION_PROMPT",
        "AGENT_MEMORY_EXTRACTION_PROMPT",
    ):
        text = getattr(prompt_config, name)
        assert _dates_in(text), name
        assert '{"facts"' in text, name
        assert '{{"facts"' not in text, name


def test_resolve_dates_still_works(monkeypatch):
    monkeypatch.setattr(prompt_config, "datetime", _FakeClock("2026-03-05"))
    current, observation = prompt_config._resolve_dates()
    assert (current, observation) == ("2026-03-05", "2026-03-05")
