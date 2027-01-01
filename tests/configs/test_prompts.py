from mem0.configs import prompts


def test_get_update_memory_messages():
    retrieved_old_memory_dict = [{"id": "1", "text": "old memory 1"}]
    response_content = ["new fact"]
    custom_update_memory_prompt = "custom prompt determining memory update"

    ## When custom update memory prompt is provided
    ##
    result = prompts.get_update_memory_messages(
        retrieved_old_memory_dict, response_content, custom_update_memory_prompt
    )
    assert result.startswith(custom_update_memory_prompt)

    ## When custom update memory prompt is not provided
    ##
    result = prompts.get_update_memory_messages(retrieved_old_memory_dict, response_content, None)
    assert result.startswith(prompts.DEFAULT_UPDATE_MEMORY_PROMPT)


def test_get_update_memory_messages_empty_memory():
    # Test with None for retrieved_old_memory_dict
    result = prompts.get_update_memory_messages(
        None, 
        ["new fact"], 
        None
    )
    assert "Current memory is empty" in result

    # Test with empty list for retrieved_old_memory_dict
    result = prompts.get_update_memory_messages(
        [], 
        ["new fact"], 
        None
    )
    assert "Current memory is empty" in result


def test_get_update_memory_messages_non_empty_memory():
    # Non-empty memory scenario
    memory_data = [{"id": "1", "text": "existing memory"}]
    result = prompts.get_update_memory_messages(
        memory_data, 
        ["new fact"], 
        None
    )
    # Check that the memory data is displayed
    assert str(memory_data) in result
    # And that the non-empty memory message is present
    assert "current content of my memory" in result


def test_additive_extraction_prompt_uses_local_date(monkeypatch):
    from datetime import datetime, timezone

    class FakeDateTime:
        @classmethod
        def now(cls, tz=None):
            if tz is timezone.utc:
                return datetime(2026, 12, 21, 19, 0, 0, tzinfo=timezone.utc)
            return datetime(2026, 12, 22, 1, 0, 0)

    monkeypatch.setattr(prompts, "datetime", FakeDateTime)

    prompt = prompts.generate_additive_extraction_prompt(new_messages=[])
    assert "## Current Date\n2026-12-22" in prompt
    assert "## Observation Date\n2026-12-22" in prompt

    explicit = prompts.generate_additive_extraction_prompt(
        new_messages=[],
        current_date="2026-01-15",
        timestamp="2026-01-10",
    )
    assert "## Current Date\n2026-01-15" in explicit
    assert "## Observation Date\n2026-01-10" in explicit
