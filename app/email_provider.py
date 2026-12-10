from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Base class for provider failures."""


class PermanentProviderError(ProviderError):
    """Failure that must not be retried (invalid payload, auth, etc.)."""


class TransientProviderError(ProviderError):
    """Failure that can be retried (429, 5xx, transport)."""


SleepFn = Callable[[float], Awaitable[None]]


class ResendProvider:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str,
        timeout: float = 20.0,
        max_retries: int = 3,
        base_delay: float = 1.0,
        sleep: SleepFn = asyncio.sleep,
    ) -> None:
        if not api_key:
            raise ValueError("api_key obrigatoria")
        self._api_key = api_key
        self._max_retries = max_retries
        self._base_delay = base_delay
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> ResendProvider:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def _delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
        return self._base_delay * (2**attempt) + random.uniform(0, 0.5)

    async def send(
        self,
        *,
        to: str,
        subject: str,
        html: str,
        text: str,
        idempotency_key: str,
        from_address: str,
        reply_to: str | None = None,
    ) -> str:
        payload: dict[str, object] = {
            "from": from_address,
            "to": [to],
            "subject": subject,
            "html": html,
            "text": text,
        }
        if reply_to:
            payload["reply_to"] = reply_to
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Idempotency-Key": idempotency_key,
        }

        last_error: ProviderError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = await self._client.post("/emails", json=payload, headers=headers)
            except httpx.TransportError as exc:
                last_error = TransientProviderError(f"transport: {exc}")
                if attempt >= self._max_retries:
                    break
                await self._sleep(self._delay(attempt, None))
                continue

            if response.status_code in (200, 201, 202):
                try:
                    data = response.json()
                except ValueError:
                    data = {}
                return str(data.get("id", ""))

            if response.status_code == 429 or 500 <= response.status_code < 600:
                last_error = TransientProviderError(f"status={response.status_code}")
                if attempt >= self._max_retries:
                    break
                await self._sleep(self._delay(attempt, response.headers.get("Retry-After")))
                continue

            raise PermanentProviderError(
                f"status={response.status_code} body={response.text[:300]}"
            )

        raise last_error or TransientProviderError("falha desconhecida no provedor")
