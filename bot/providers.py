from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from .config import PROVIDERS, Settings
from .context import bounded_messages

log = logging.getLogger("router")
THINK = re.compile(r"<think>.*?(?:</think>|$)", re.S)


class AllFailed(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors or ["Nessun modello disponibile"]
        super().__init__("; ".join(self.errors))


class BudgetExceeded(Exception):
    pass


class RequestBudget:
    """Count actual HTTP attempts, including failed calls and failover attempts."""

    def __init__(self, limit: int):
        if limit < 1:
            raise ValueError("Request budget must be positive")
        self.limit = limit
        self.used = 0

    @property
    def remaining(self) -> int:
        return self.limit - self.used

    def take(self) -> None:
        if self.remaining <= 0:
            raise BudgetExceeded
        self.used += 1


def _retry_after(headers: httpx.Headers, default: int = 60) -> int:
    value = headers.get("retry-after")
    if value is None:
        return default
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return default
    if not math.isfinite(seconds):
        return default
    return max(1, min(math.ceil(seconds), 86400))


class Router:
    """Route requests with an overall deadline and separate model and provider cooldowns."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.s = settings
        self.client = client
        self.cool: dict[str, float] = {}
        self.provider_cool: dict[str, float] = {}

    def remaining(self, alias: str) -> int:
        model = self.s.models.get(alias)
        deadline = max(self.cool.get(alias, 0), self.provider_cool.get(model.provider, 0) if model else 0)
        return max(0, math.ceil(deadline - time.monotonic()))

    def _pause(self, alias: str, secs: int) -> None:
        self.cool[alias] = time.monotonic() + secs

    async def complete(
        self, messages: list[dict], preferred: str | None = None, strict: bool = False,
        *, budget: RequestBudget | None = None, max_tokens: int | None = None,
    ) -> tuple[str, str]:
        messages = bounded_messages(messages, self.s.history_chars)
        try:
            async with asyncio.timeout(self.s.reply_timeout):
                return await self._complete(messages, preferred, strict, budget, max_tokens)
        except TimeoutError:
            raise AllFailed(["Tempo massimo di risposta raggiunto, riprova tra poco"]) from None

    async def _complete(
        self, messages: list[dict], preferred: str | None, strict: bool,
        budget: RequestBudget | None, max_tokens: int | None,
    ) -> tuple[str, str]:
        if strict:
            order = [preferred] if preferred in self.s.models else []
        else:
            order = ([preferred] if preferred in self.s.models else []) + [
                a for a in self.s.chain if a != preferred
            ]
        errors: list[str] = []

        for alias in dict.fromkeys(order):
            remaining = self.remaining(alias)
            if remaining:
                errors.append(f"{alias}: in pausa {remaining}s")
                continue
            m = self.s.models[alias]
            base = PROVIDERS[m.provider][0]
            if budget is not None:
                budget.take()
            try:
                async with asyncio.timeout(self.s.request_timeout):
                    r = await self.client.post(
                        f"{base}/chat/completions",
                        headers={"Authorization": f"Bearer {self.s.keys[m.provider]}"},
                        json={**m.extra_body, "model": m.id, "messages": messages,
                              "max_tokens": min(self.s.max_tokens, max_tokens) if max_tokens is not None else self.s.max_tokens},
                        timeout=httpx.Timeout(self.s.request_timeout, connect=min(10, self.s.request_timeout)),
                    )
            except (httpx.HTTPError, TimeoutError) as e:
                self._pause(alias, 30)
                errors.append(f"{alias}: rete ({type(e).__name__})")
                continue

            if r.status_code == 200:
                finish = None
                try:
                    choice = r.json()["choices"][0]
                    finish = choice.get("finish_reason")
                    text = THINK.sub("", choice["message"]["content"] or "").strip()
                except (AttributeError, KeyError, IndexError, TypeError, ValueError):
                    text = ""
                if text:
                    return text, alias
                if finish == "length":
                    errors.append(f"{alias}: limite token raggiunto prima della risposta")
                    continue
                self._pause(alias, 120)
                errors.append(f"{alias}: risposta vuota o non valida")
                continue

            code = r.status_code
            if code == 401:
                # Do not retry the same invalid key for every model from this provider.
                self.provider_cool[m.provider] = time.monotonic() + 3600
            elif code == 403:
                self._pause(alias, 3600)
            elif code in (404, 410):
                self._pause(alias, 600)
            elif code == 429:
                self._pause(alias, _retry_after(r.headers))
            elif code not in (400, 413, 422):
                self._pause(alias, 30)
            # Prompt errors do not mean that the model is unavailable.
            # Do not log response bodies: some providers echo the prompt in errors.
            log.warning("%s -> HTTP %s", alias, code)
            errors.append(f"{alias}: HTTP {code}")

        raise AllFailed(errors)
