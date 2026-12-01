from __future__ import annotations

import base64
import json

import pytest
from app_server_harness import AppServerHarness

from openai_codex import Codex, CodexConfig, InvalidRequestError
from openai_codex.generated.v2_all import (
    ChatgptAuthTokensLoginAccountParams,
    LoginAccountParams,
)


def _app_server_config(harness: AppServerHarness) -> CodexConfig:
    """Build an isolated login config without inheriting ambient API-key auth."""
    config = harness.app_server_config()
    config.env = {**(config.env or {}), "OPENAI_API_KEY": ""}
    return config


def test_copilot_distribution_rejects_api_key_login_without_inference(tmp_path) -> None:
    """The SDK must surface the distribution's OpenAI login rejection."""
    with AppServerHarness(tmp_path, requires_openai_auth=True) as harness:
        with Codex(config=_app_server_config(harness)) as codex:
            with pytest.raises(
                InvalidRequestError, match="OpenAI and ChatGPT services are disabled"
            ):
                codex.login_api_key("sk-sdk-login-test")
        assert harness.responses.requests() == []
        assert not (harness.codex_home / "auth.json").exists()


def test_copilot_distribution_rejects_chatgpt_token_login_without_inference(tmp_path) -> None:
    """Externally supplied ChatGPT tokens cannot bypass the login boundary."""
    account_id = "workspace-sdk-chatgpt"

    def _encode(payload: dict[str, object]) -> str:
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    # Supply the expected claims so the test exercises the distribution's login policy.
    header = _encode({"alg": "none", "typ": "JWT"})
    claims = _encode(
        {
            "email": "sdk-chatgpt@example.com",
            "https://api.openai.com/auth": {
                "chatgpt_account_id": account_id,
                "chatgpt_plan_type": "pro",
            },
        }
    )
    access_token = f"{header}.{claims}.sig"

    with AppServerHarness(tmp_path, requires_openai_auth=True) as harness:
        with Codex(config=_app_server_config(harness)) as codex:
            with pytest.raises(
                InvalidRequestError, match="OpenAI and ChatGPT services are disabled"
            ):
                codex._client.account_login_start(
                    LoginAccountParams(
                        root=ChatgptAuthTokensLoginAccountParams(
                            access_token=access_token,
                            chatgpt_account_id=account_id,
                            chatgpt_plan_type="pro",
                            type="chatgptAuthTokens",
                        )
                    )
                )
        assert harness.responses.requests() == []
        assert not (harness.codex_home / "auth.json").exists()
