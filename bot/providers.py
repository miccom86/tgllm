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
THINK = re.compile(r"<think>.*?</think>", re.S)


class AllFailed(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors or ["Nessun modello disponibile"]
        super().__init__("; ".join(self.errors))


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
    """Failover con scadenza complessiva e pause distinte per modello e provider."""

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
        self, messages: list[dict], preferred: str | None = None, strict: bool = False
    ) -> tuple[str, str]:
        messages = bounded_messages(messages, self.s.history_chars)
        try:
            async with asyncio.timeout(self.s.reply_timeout):
                return await self._complete(messages, preferred, strict)
        except TimeoutError:
            raise AllFailed(["Tempo massimo di risposta raggiunto, riprova tra poco"]) from None

    async def _complete(self, messages: list[dict], preferred: str | None, strict: bool) -> tuple[str, str]:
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
            try:
                async with asyncio.timeout(self.s.request_timeout):
                    r = await self.client.post(
                        f"{base}/chat/completions",
                        headers={"Authorization": f"Bearer {self.s.keys[m.provider]}"},
                        json={"model": m.id, "messages": messages, "max_tokens": self.s.max_tokens},
                        timeout=httpx.Timeout(self.s.request_timeout, connect=min(10, self.s.request_timeout)),
                    )
            except (httpx.HTTPError, TimeoutError) as e:
                self._pause(alias, 30)
                errors.append(f"{alias}: rete ({type(e).__name__})")
                continue

            if r.status_code == 200:
                try:
                    text = THINK.sub("", r.json()["choices"][0]["message"]["content"] or "").strip()
                except (KeyError, IndexError, TypeError, ValueError):
                    text = ""
                if text:
                    return text, alias
                self._pause(alias, 120)
                errors.append(f"{alias}: risposta vuota o non valida")
                continue

            code = r.status_code
            if code == 401:
                # Non riprovare la stessa chiave per ogni modello del provider.
                self.provider_cool[m.provider] = time.monotonic() + 3600
            elif code == 403:
                self._pause(alias, 3600)
            elif code == 404:
                self._pause(alias, 600)
            elif code == 429:
                self._pause(alias, _retry_after(r.headers))
            elif code not in (400, 413, 422):
                self._pause(alias, 30)
            # Gli errori del prompt non indicano un modello indisponibile.
            # Non registrare il corpo: alcuni provider vi ripetono il prompt.
            log.warning("%s -> HTTP %s", alias, code)
            errors.append(f"{alias}: HTTP {code}")

        raise AllFailed(errors)
