from __future__ import annotations

import httpx
import pytest
import respx

from app.email_provider import (
    PermanentProviderError,
    ResendProvider,
    TransientProviderError,
)

BASE_URL = "https://api.resend.test"


async def _noop_sleep(_seconds: float) -> None:
    return None


def _provider(max_retries: int = 0) -> ResendProvider:
    return ResendProvider(
        "re_test",
        base_url=BASE_URL,
        timeout=1.0,
        max_retries=max_retries,
        base_delay=0.0,
        sleep=_noop_sleep,
    )


async def _send(provider: ResendProvider) -> str:
    return await provider.send(
        to="dest@exemplo.com",
        subject="Assunto",
        html="<p>Oi</p>",
        text="Oi",
        idempotency_key="1:welcome:2026-01-01",
        from_address="Formacao Python <onboarding@resend.dev>",
    )


@respx.mock
async def test_send_success_returns_message_id_and_idempotency_key() -> None:
    route = respx.post(f"{BASE_URL}/emails").mock(
        return_value=httpx.Response(200, json={"id": "msg_123"})
    )
    provider = _provider()
    try:
        message_id = await _send(provider)
    finally:
        await provider.aclose()

    assert message_id == "msg_123"
    request = route.calls.last.request
    assert request.headers["Idempotency-Key"] == "1:welcome:2026-01-01"
    assert request.headers["Authorization"] == "Bearer re_test"


@respx.mock
async def test_429_retries_and_succeeds() -> None:
    respx.post(f"{BASE_URL}/emails").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"id": "msg_after_retry"}),
        ]
    )
    provider = _provider(max_retries=1)
    try:
        message_id = await _send(provider)
    finally:
        await provider.aclose()
    assert message_id == "msg_after_retry"


@respx.mock
async def test_5xx_exhausts_retries() -> None:
    respx.post(f"{BASE_URL}/emails").mock(return_value=httpx.Response(503))
    provider = _provider(max_retries=1)
    try:
        with pytest.raises(TransientProviderError):
            await _send(provider)
    finally:
        await provider.aclose()


@respx.mock
async def test_4xx_is_permanent() -> None:
    respx.post(f"{BASE_URL}/emails").mock(
        return_value=httpx.Response(422, json={"message": "invalid"})
    )
    provider = _provider(max_retries=3)
    try:
        with pytest.raises(PermanentProviderError):
            await _send(provider)
    finally:
        await provider.aclose()
