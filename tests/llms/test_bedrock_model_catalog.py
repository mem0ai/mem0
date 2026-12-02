from unittest.mock import patch

import boto3
import pytest
from botocore.stub import Stubber

from mem0.configs.llms.aws_bedrock import AWSBedrockConfig
from mem0.llms.aws_bedrock import AWSBedrockLLM

KNOWN_MODEL = "anthropic.claude-3-5-sonnet-20240620-v1:0"
QWEN_MODEL = "qwen.qwen3-32b-v1:0"


def summary(model_id, provider=None):
    result = {
        "modelId": model_id,
        "modelArn": f"arn:aws:bedrock:us-east-1::foundation-model/{model_id}",
        "inputModalities": ["TEXT"],
        "outputModalities": ["TEXT"],
        "responseStreamingSupported": True,
    }
    if provider is not None:
        result["providerName"] = provider
    return result


@pytest.fixture
def llm_and_stubber():
    config = AWSBedrockConfig(
        model=KNOWN_MODEL, aws_region="us-east-1", aws_access_key_id="testing", aws_secret_access_key="testing"
    )
    runtime = boto3.client("bedrock-runtime", **config.get_aws_config())
    catalog = boto3.client("bedrock", **config.get_aws_config())
    try:
        with Stubber(catalog) as stubber:
            stubber.add_response("list_foundation_models", {"modelSummaries": [summary(KNOWN_MODEL, "Anthropic")]}, {})
            with patch(
                "mem0.llms.aws_bedrock.boto3.client",
                side_effect=lambda service, **kwargs: runtime if service == "bedrock-runtime" else catalog,
            ):
                yield AWSBedrockLLM(config), stubber
    finally:
        runtime.close()
        catalog.close()


@pytest.mark.parametrize(
    ("summaries", "expected_ids", "expected_providers"),
    [
        (
            [summary(KNOWN_MODEL, "Anthropic"), summary(QWEN_MODEL, "Qwen")],
            [KNOWN_MODEL, QWEN_MODEL],
            ["anthropic", "qwen"],
        ),
        ([summary(QWEN_MODEL, "Qwen")], [QWEN_MODEL], ["qwen"]),
        ([summary(QWEN_MODEL)], [QWEN_MODEL], ["qwen"]),
        ([summary(KNOWN_MODEL, "Anthropic")], [KNOWN_MODEL], ["anthropic"]),
        ([], [], []),
    ],
    ids=["mixed", "unlisted-provider", "missing-provider-name", "known-provider", "empty"],
)
def test_model_catalog_keeps_models_outside_inference_provider_allowlist(
    llm_and_stubber, summaries, expected_ids, expected_providers
):
    llm, stubber = llm_and_stubber
    stubber.add_response("list_foundation_models", {"modelSummaries": summaries}, {})

    models = llm.list_available_models()

    assert [model["model_id"] for model in models] == expected_ids
    assert [model["provider"] for model in models] == expected_providers
    assert [model["modelArn"] for model in models] == [item["modelArn"] for item in summaries]
    assert all(model["inputModalities"] == ["TEXT"] for model in models)
    stubber.assert_no_pending_responses()


def test_model_catalog_keeps_service_error_fallback(llm_and_stubber):
    llm, stubber = llm_and_stubber
    stubber.add_client_error("list_foundation_models", service_error_code="AccessDeniedException", expected_params={})

    assert llm.list_available_models() == []
    stubber.assert_no_pending_responses()
