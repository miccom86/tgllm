from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

# Tutti compatibili con l'API OpenAI /chat/completions
PROVIDERS = {
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
}


@dataclass(frozen=True)
class Model:
    alias: str
    provider: str
    id: str
    desc: str = ""


@dataclass(frozen=True)
class Friend:
    name: str
    emoji: str
    model: str
    persona: str
    token: str = ""


@dataclass
class Settings:
    token: str
    allowed: set[int]
    history: int
    max_tokens: int
    system: str
    show_model: bool
    db_path: str
    keys: dict[str, str]
    models: dict[str, Model]
    chain: list[str]
    friends: list[Friend] = field(default_factory=list)
    friends_rounds: int = 1


def load() -> Settings:
    for f in ("keys.env", "settings.env", ".env"):  # .env facoltativo (compatibilita')
        load_dotenv(f)
    cfg = yaml.safe_load(Path(os.getenv("MODELS_FILE", "models.yaml")).read_text(encoding="utf-8"))

    keys = {p: os.getenv(env, "").strip() for p, (_, env) in PROVIDERS.items()}
    keys = {p: k for p, k in keys.items() if k}

    models = {
        alias: Model(alias, m["provider"], m["id"], m.get("desc", ""))
        for alias, m in cfg["models"].items()
        if m["provider"] in keys
    }
    if not models:
        raise SystemExit("Nessuna chiave API valida nel .env: imposta almeno un provider.")
    chain = [a for a in cfg.get("chain", list(models)) if a in models] or list(models)

    friends: list[Friend] = []
    fp = Path(os.getenv("FRIENDS_FILE", "friends.yaml"))
    if fp.exists():
        for f in (yaml.safe_load(fp.read_text(encoding="utf-8")) or {}).get("friends", []):
            if f["model"] in models:  # solo se il provider ha la chiave
                tok = os.getenv(f.get("token_env", ""), "").strip() if f.get("token_env") else ""
                friends.append(Friend(f["name"], f.get("emoji", "💬"), f["model"], f.get("persona", ""), tok))

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN mancante nel .env")

    allowed = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}

    return Settings(
        token=token,
        allowed=allowed,
        history=int(os.getenv("HISTORY_MESSAGES", "20")),
        max_tokens=int(os.getenv("MAX_TOKENS", "2048")),
        system=os.getenv("SYSTEM_PROMPT", "Sei un assistente utile e conciso."),
        show_model=os.getenv("SHOW_MODEL", "true").lower() == "true",
        db_path=os.getenv("DB_PATH", "data/chat.db"),
        keys=keys,
        models=models,
        chain=chain,
        friends=friends,
        friends_rounds=max(1, min(3, int(os.getenv("FRIENDS_ROUNDS", "1")))),
    )
