import json
from unittest.mock import patch

import boto3
import pytest
from botocore.stub import Stubber

from mem0.configs.llms.aws_bedrock import AWSBedrockConfig
from mem0.llms.aws_bedrock import AWSBedrockLLM

CLAUDE = "anthropic.claude-3-5-sonnet-20240620-v1:0"


@pytest.fixture
def runtime_clients():
    settings = {"region_name": "us-east-1", "aws_access_key_id": "testing", "aws_secret_access_key": "testing"}
    runtime = boto3.client("bedrock-runtime", **settings)
    catalog = boto3.client("bedrock", **settings)
    try:
        with Stubber(runtime) as runtime_stub, Stubber(catalog) as catalog_stub:
            with patch(
                "mem0.llms.aws_bedrock.boto3.client",
                side_effect=lambda service, **kwargs: runtime if service == "bedrock-runtime" else catalog,
            ):
                yield runtime_stub, catalog_stub
    finally:
        runtime.close()
        catalog.close()


def make_llm(model, catalog_stub):
    catalog_stub.add_response(
        "list_foundation_models",
        {"modelSummaries": [{"modelId": model, "modelArn": f"arn:aws:bedrock:us-east-1::foundation-model/{model}"}]},
        {},
    )
    return AWSBedrockLLM(
        AWSBedrockConfig(
            model=model, aws_region="us-east-1", aws_access_key_id="testing", aws_secret_access_key="testing"
        )
    )


def probe(model):
    return {
        "modelId": model,
        "messages": [{"role": "user", "content": [{"text": "test"}]}],
        "inferenceConfig": {"maxTokens": 10},
    }


def response():
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": "OK"}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
        "metrics": {"latencyMs": 1},
    }


@pytest.mark.parametrize("model", [CLAUDE, "amazon.nova-lite-v1:0", "minimax.minimax-m2.5"])
def test_access_check_uses_valid_converse_request(runtime_clients, model):
    runtime_stub, catalog_stub = runtime_clients
    llm = make_llm(model, catalog_stub)
    runtime_stub.add_response("converse", response(), probe(model))

    assert llm.validate_model_access() is True
    runtime_stub.assert_no_pending_responses()
    catalog_stub.assert_no_pending_responses()


def test_access_check_keeps_legacy_invoke_model_path(runtime_clients):
    runtime_stub, catalog_stub = runtime_clients
    model = "meta.llama3-8b-instruct-v1:0"
    llm = make_llm(model, catalog_stub)
    runtime_stub.add_response(
        "invoke_model",
        {"body": b'{"generation":"OK"}', "contentType": "application/json"},
        {
            "body": json.dumps({"prompt": "test"}),
            "modelId": model,
            "accept": "application/json",
            "contentType": "application/json",
        },
    )

    assert llm.validate_model_access() is True
    runtime_stub.assert_no_pending_responses()


def test_access_check_still_returns_false_on_service_denial(runtime_clients):
    runtime_stub, catalog_stub = runtime_clients
    llm = make_llm(CLAUDE, catalog_stub)
    runtime_stub.add_client_error("converse", service_error_code="AccessDeniedException", expected_params=probe(CLAUDE))

    assert llm.validate_model_access() is False
    runtime_stub.assert_no_pending_responses()
