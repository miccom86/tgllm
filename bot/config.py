from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

# All providers support the OpenAI-compatible /chat/completions API.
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
    extra_body: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Friend:
    name: str
    emoji: str
    model: str
    persona: str
    token: str = ""
    role: str = ""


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
    history_chars: int = 24000
    stored_messages: int = 200
    request_timeout: int = 45
    reply_timeout: int = 90
    friends_timeout: int = 180
    concurrent_chats: int = 8
    friends_mode: str = "smart"
    friends_max_replies: int = 2
    friends_max_requests: int = 8
    user_preferences: str = ""


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
        if value < 1:
            raise ValueError
        return value
    except ValueError:
        raise ValueError(f"{name} deve essere un intero maggiore di zero") from None


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ValueError(f"Impossibile leggere {path}: {type(e).__name__}") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path} deve contenere una mappa YAML")
    return data


def load() -> Settings:
    for f in ("keys.env", "settings.env", ".env"):  # Optional legacy .env support.
        load_dotenv(f)
    cfg = _read_yaml(Path(os.getenv("MODELS_FILE", "models.yaml")))
    if not isinstance(cfg.get("models"), dict) or not cfg["models"]:
        raise ValueError("models.yaml: la sezione models deve essere una mappa non vuota")
    for alias, model in cfg["models"].items():
        if (not isinstance(alias, str) or not alias or not isinstance(model, dict)
                or not isinstance(model.get("provider"), str) or model["provider"] not in PROVIDERS
                or not isinstance(model.get("id"), str) or not model["id"].strip()):
            raise ValueError("models.yaml: ogni modello richiede alias, provider noto e id non vuoto")
        extra = model.get("extra_body", {})
        if (not isinstance(extra, dict) or any(not isinstance(k, str) for k in extra)
                or {"model", "messages", "max_tokens"}.intersection(extra)):
            raise ValueError("models.yaml: extra_body deve essere una mappa senza model, messages o max_tokens")
    configured_chain = cfg.get("chain", list(cfg["models"]))
    if (not isinstance(configured_chain, list)
            or any(not isinstance(a, str) or a not in cfg["models"] for a in configured_chain)):
        raise ValueError("models.yaml: chain deve essere una lista di alias esistenti")

    keys = {p: os.getenv(env, "").strip() for p, (_, env) in PROVIDERS.items()}
    keys = {p: k for p, k in keys.items() if k}

    models = {
        alias: Model(alias, m["provider"], m["id"], m.get("desc", ""), m.get("extra_body", {}))
        for alias, m in cfg["models"].items()
        if m["provider"] in keys
    }
    if not models:
        raise SystemExit("Nessuna chiave API in keys.env: imposta almeno un provider.")
    chain = list(dict.fromkeys(a for a in configured_chain if a in models)) or list(models)

    friends: list[Friend] = []
    fp = Path(os.getenv("FRIENDS_FILE", "friends.yaml"))
    if fp.exists():
        roster = _read_yaml(fp).get("friends", [])
        if not isinstance(roster, list):
            raise ValueError("friends.yaml: friends deve essere una lista")
        names = set()
        for f in roster:
            if (not isinstance(f, dict) or not isinstance(f.get("name"), str)
                    or not f["name"].strip() or not isinstance(f.get("model"), str)
                    or f["model"] not in cfg["models"]
                    or not all(isinstance(f.get(k, ""), str) for k in ("emoji", "persona", "token_env", "role"))):
                raise ValueError("friends.yaml: ogni amico richiede nome, modello esistente e campi testuali")
            if f["name"].casefold() in names:
                raise ValueError("friends.yaml: i nomi degli amici devono essere univoci")
            names.add(f["name"].casefold())
            if f["model"] in models:  # Only include friends whose provider has an API key.
                tok = os.getenv(f.get("token_env", ""), "").strip() if f.get("token_env") else ""
                friends.append(Friend(f["name"], f.get("emoji", "💬"), f["model"], f.get("persona", ""), tok, f.get("role", "")))

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN mancante in keys.env")

    try:
        allowed = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}
        if any(x <= 0 for x in allowed):
            raise ValueError
    except ValueError:
        raise ValueError("ALLOWED_USER_IDS deve contenere ID positivi separati da virgole") from None

    friends_mode = os.getenv("FRIENDS_MODE", "smart").strip().lower()
    if friends_mode not in ("smart", "all"):
        raise ValueError("FRIENDS_MODE deve essere smart oppure all")

    return Settings(
        token=token,
        allowed=allowed,
        history=_positive_int("HISTORY_MESSAGES", 20),
        max_tokens=_positive_int("MAX_TOKENS", 2048),
        system=os.getenv("SYSTEM_PROMPT", "Sei un assistente utile e conciso."),
        show_model=os.getenv("SHOW_MODEL", "true").lower() == "true",
        db_path=os.getenv("DB_PATH", "data/chat.db"),
        keys=keys,
        models=models,
        chain=chain,
        friends=friends,
        friends_rounds=min(3, _positive_int("FRIENDS_ROUNDS", 1)),
        history_chars=_positive_int("HISTORY_CHARS", 24000),
        stored_messages=max(_positive_int("STORED_MESSAGES", 200), _positive_int("HISTORY_MESSAGES", 20) + 2),
        request_timeout=_positive_int("REQUEST_TIMEOUT", 45),
        reply_timeout=_positive_int("REPLY_TIMEOUT", 90),
        friends_timeout=_positive_int("FRIENDS_TIMEOUT", 180),
        concurrent_chats=_positive_int("CONCURRENT_CHATS", 8),
        friends_mode=friends_mode,
        friends_max_replies=_positive_int("FRIENDS_MAX_REPLIES", 2),
        friends_max_requests=_positive_int("FRIENDS_MAX_REQUESTS", 8),
        user_preferences=os.getenv("USER_PREFERENCES", "").strip(),
    )
