"""Elenca gli ID modello disponibili per ogni provider con chiave nel .env.
Uso: python -m tools.list_models [filtro]   es.  python -m tools.list_models qwen
"""
import os
import sys

import httpx
from dotenv import load_dotenv

from bot.config import PROVIDERS

for _f in ("keys.env", "settings.env", ".env"):
    load_dotenv(_f)
flt = sys.argv[1].lower() if len(sys.argv) > 1 else ""

for name, (base, env) in PROVIDERS.items():
    key = os.getenv(env, "").strip()
    if not key:
        continue
    print(f"\n== {name} ==")
    try:
        r = httpx.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
        r.raise_for_status()
        ids = sorted(m["id"] for m in r.json().get("data", []))
    except Exception as e:  # noqa: BLE001
        print(f"errore: {e}")
        continue
    if name == "openrouter":
        ids = [i for i in ids if i.endswith(":free")]
    for i in ids:
        if flt in i.lower():
            print(i)
