from typing import Optional

from pydantic import BaseModel, Field, field_validator


class LlmConfig(BaseModel):
    provider: str = Field(description="Provider of the LLM (e.g., 'ollama', 'openai')", default="openai")
    config: Optional[dict] = Field(description="Configuration for the specific LLM", default={})

    @field_validator("provider")
    def validate_provider(cls, provider):
        if provider in (
            "openai",
            "ollama",
            "anthropic",
            "groq",
            "together",
            "aws_bedrock",
            "litellm",
            "azure_openai",
            "openai_structured",
            "azure_openai_structured",
            "gemini",
            "deepseek",
            "minimax",
            "xai",
            "sarvam",
            "lmstudio",
            "vllm",
            "langchain",
        ):
            return provider
        else:
            raise ValueError(f"Unsupported LLM provider: {provider}")
