import copy
from typing import Any, List

import pytest
from pydantic import Field

pytest.importorskip("langchain", reason="langchain not installed")

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from mem0.configs.llms.base import BaseLlmConfig
from mem0.llms.langchain import LangchainLLM


class RecordingChatModel(BaseChatModel):
    seen_messages: List[BaseMessage] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.seen_messages = messages
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="OK"))])

    def bind_tools(self, tools, *, tool_choice=None, **kwargs: Any):
        return self


@pytest.mark.parametrize("with_tools", [False, True])
@pytest.mark.parametrize("count", [1, 2])
def test_generate_response_preserves_tool_call_history(with_tools, count):
    calls = [
        {"id": f"call-{index}", "type": "function", "function": {"name": "lookup", "arguments": f'{{"key": {index}}}'}}
        for index in range(count)
    ]
    messages = [
        {"role": "system", "content": "Use the retrieved facts."},
        {"role": "user", "content": "What did you find?"},
        {"role": "assistant", "content": "", "tool_calls": calls},
        *[{"role": "tool", "content": f"fact-{index}", "tool_call_id": f"call-{index}"} for index in range(count)],
    ]
    original = copy.deepcopy(messages)
    model = RecordingChatModel()
    llm = LangchainLLM(BaseLlmConfig(model=model))
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]

    result = llm.generate_response(messages, tools=tools if with_tools else None)

    assert result == ({"content": "OK", "tool_calls": []} if with_tools else "OK")
    assert len(model.seen_messages) == 3 + count
    assistant = model.seen_messages[2]
    assert isinstance(assistant, AIMessage)
    assert assistant.tool_calls == [
        {"name": "lookup", "args": {"key": index}, "id": f"call-{index}", "type": "tool_call"} for index in range(count)
    ]
    for index, result_message in enumerate(model.seen_messages[3:]):
        assert isinstance(result_message, ToolMessage)
        assert result_message.tool_call_id == f"call-{index}"
        assert result_message.content == f"fact-{index}"
    assert messages == original


def test_generate_response_preserves_named_text_messages():
    model = RecordingChatModel()
    llm = LangchainLLM(BaseLlmConfig(model=model))

    assert llm.generate_response([{"role": "user", "content": "Hi", "name": "alice"}]) == "OK"

    assert model.seen_messages[0].content == "Hi"
    assert model.seen_messages[0].name == "alice"
