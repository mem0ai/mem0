import time
from datetime import datetime, timezone

import pytest

from mem0.configs.prompts import _resolve_dates, generate_additive_extraction_prompt


def _utc_day_differs_tz() -> str:
    """A zone whose calendar day differs from UTC's right now."""
    return "Etc/GMT+12" if datetime.now(timezone.utc).hour < 12 else "Etc/GMT-14"


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="tzset is unix only")
def test_resolve_dates_uses_the_local_calendar_day(monkeypatch):
    monkeypatch.setenv("TZ", _utc_day_differs_tz())
    time.tzset()
    try:
        local_day = datetime.now().date().isoformat()
        utc_day = datetime.now(timezone.utc).date().isoformat()
        assert local_day != utc_day
        current_date, observation_date = _resolve_dates()
        assert current_date == local_day
        assert observation_date == local_day
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="tzset is unix only")
def test_extraction_prompt_dates_use_the_local_calendar_day(monkeypatch):
    monkeypatch.setenv("TZ", _utc_day_differs_tz())
    time.tzset()
    try:
        local_day = datetime.now().date().isoformat()
        prompt = generate_additive_extraction_prompt(new_messages=[])
        current = prompt.split("## Current Date\n")[1].split("\n")[0]
        observation = prompt.split("## Observation Date\n")[1].split("\n")[0]
        assert current == local_day
        assert observation == local_day
    finally:
        monkeypatch.undo()
        time.tzset()


def test_explicit_dates_are_kept():
    assert _resolve_dates("2020-01-02", "2020-01-01") == ("2020-01-02", "2020-01-01")
