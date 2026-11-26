from __future__ import annotations

import logging
import re
import time

import httpx

from .config import PROVIDERS, Settings

log = logging.getLogger("router")
THINK = re.compile(r"<think>.*?</think>", re.S)


class AllFailed(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _retry_after(headers: httpx.Headers, default: int = 60) -> int:
    try:
        return max(1, min(int(float(headers.get("retry-after", default))), 300))
    except ValueError:
        return default


class Router:
    """Prova il modello preferito, poi la catena di failover. Mette in pausa i modelli che falliscono."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.s = settings
        self.client = client
        self.cool: dict[str, float] = {}

    def remaining(self, alias: str) -> int:
        return max(0, int(self.cool.get(alias, 0) - time.time()))

    def _pause(self, alias: str, secs: int) -> None:
        self.cool[alias] = time.time() + secs

    async def complete(
        self, messages: list[dict], preferred: str | None = None, strict: bool = False
    ) -> tuple[str, str]:
        """strict=True: usa solo il modello richiesto, senza ripiegare sugli altri."""
        if strict:
            order = [preferred] if preferred in self.s.models else []
        else:
            order = ([preferred] if preferred in self.s.models else []) + [
                a for a in self.s.chain if a != preferred
            ]
        errors: list[str] = []

        for alias in order:
            if self.remaining(alias):
                errors.append(f"{alias}: in pausa {self.remaining(alias)}s")
                continue
            m = self.s.models[alias]
            base = PROVIDERS[m.provider][0]
            try:
                r = await self.client.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {self.s.keys[m.provider]}"},
                    json={"model": m.id, "messages": messages, "max_tokens": self.s.max_tokens},
                )
            except httpx.HTTPError as e:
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
                errors.append(f"{alias}: risposta vuota")
                continue

            code = r.status_code
            if code in (401, 403):
                secs = 3600  # chiave errata o accesso negato
            elif code in (400, 404, 422):
                secs = 600  # probabile ID modello sbagliato/ritirato
            elif code == 429:
                secs = _retry_after(r.headers)
            else:
                secs = 30
            self._pause(alias, secs)
            log.warning("%s -> HTTP %s: %s", alias, code, r.text[:200].replace("\n", " "))
            errors.append(f"{alias}: HTTP {code}")

        raise AllFailed(errors)
