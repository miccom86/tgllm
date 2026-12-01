# tgllm — Your AI team in Telegram

[![Tests](https://github.com/miccom86/tgllm/actions/workflows/tests.yml/badge.svg?branch=develop)](https://github.com/miccom86/tgllm/actions/workflows/tests.yml?query=branch%3Adevelop)
[![Python](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED.svg)](https://docs.docker.com/compose/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**A self-hosted Telegram AI bot with multiple providers, automatic failover, and an assistant team that chooses who should reply.**

Ask a practical question, compare ideas, or request a critical review from the same chat. Use one model directly, let SMART mode pick a useful assistant, or mention a teammate by name. Bring your own API keys from **Groq, NVIDIA NIM, OpenRouter, or Google Gemini**; you can start with just one provider. No local GPU is needed: inference runs on the configured providers.

[Get started](#get-started) · [Meet the team](#meet-the-team) · [Commands](#commands) · [Configuration](#configuration) · [Contribute](CONTRIBUTING.md)

## Why tgllm?

- **Choose useful speakers.** SMART mode normally selects one assistant for a simple question. Explicit requests for comparison or review can receive additional contributions, within your limits.
- **Keep control of API attempts.** A per-message budget includes planning, failed calls, and failover attempts. Direct `@mentions` skip planning calls.
- **Connect several providers.** Single-model chat automatically tries the next configured model when a request fails. Friends keep their configured model identities.
- **Make the team your own.** Change names, roles, personalities, models, and communication preferences in plain configuration files. Give each friend a separate Telegram bot and avatar if you want.
- **Run a small service.** Python, Docker Compose, and SQLite; bounded history, timeouts, an explicit user allowlist, and automated tests.

Provider free tiers can be used where available. Availability, quotas, pricing, and data policies are set by each provider; tgllm does not make API usage free or bypass rate limits.

## Get started

You need Docker Engine with Docker Compose, a Telegram bot token, and at least one supported provider API key.

### 1. Download the project

```bash
git clone --branch develop https://github.com/miccom86/tgllm.git
cd tgllm
cp keys.env.example keys.env
chmod 600 keys.env
```

If you already have `keys.env`, keep it: do not overwrite it with the example when updating or switching branches.

### 2. Add your credentials

Create a Telegram bot with [@BotFather](https://t.me/BotFather) using `/newbot`. Put its token and your provider key in `keys.env`:

```dotenv
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
ALLOWED_USER_IDS=
GROQ_API_KEY=your_groq_api_key
```

The values above are placeholders. Leave unused provider keys empty. Supported providers:

| Provider | Get an API key | Environment variable |
| --- | --- | --- |
| Groq | [Groq Console](https://console.groq.com/keys) | `GROQ_API_KEY` |
| NVIDIA NIM | [NVIDIA Build](https://build.nvidia.com/) | `NVIDIA_API_KEY` |
| OpenRouter | [OpenRouter Keys](https://openrouter.ai/keys) | `OPENROUTER_API_KEY` |
| Google Gemini | [Google AI Studio](https://aistudio.google.com/apikey) | `GEMINI_API_KEY` |

`keys.env` holds all secrets and is ignored by Git. `settings.env` contains non-secret settings. Never paste real keys into issues, screenshots, or commits.

### 3. Start the bot and authorize yourself

The container runs as UID/GID `1000:1000` by default. Create its writable data directory:

```bash
mkdir -p data
sudo chown 1000:1000 data
docker compose up -d --build
docker compose logs -f
```

Adjust `user:` in `docker-compose.yml` and the directory ownership if you use different IDs. Press `Ctrl+C` to stop following logs; the bot keeps running in the background.

Open your bot in Telegram and send `/id`. Copy the number into `keys.env`:

```dotenv
ALLOWED_USER_IDS=your_numeric_telegram_user_id
```

Use comma-separated numeric IDs for multiple users. With an empty allowlist, AI requests and management commands are disabled; `/id` remains available for setup. Apply the change:

```bash
docker compose up -d --force-recreate
```

Send `/start`, then a message. For the assistant team, send `/friends on`.

### Without Docker

Use Python 3.12 or newer, create `keys.env` as above, and run:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p data
python -m bot.main
```

## Meet the team

The default roster lives in [friends.yaml](friends.yaml). Only friends whose providers have a configured API key are enabled.

| Friend | Role | What they bring |
| --- | --- | --- |
| Luca 🦙 | Practical guide | Step-by-step help with Linux, Docker, code, and everyday tasks |
| Giulia 🐉 | Analyst | Comparisons, calculations, assumptions, and fact-versus-hypothesis checks |
| Marco 🎨 | Creative partner | Writing, project ideas, and feasible alternatives |
| Sofia 🛡️ | Reviewer | Concrete errors, risks, and suggested fixes |
| Dario ✨ | Summarizer | A focused summary and a useful next action |

Roles guide contributions; they do not require everyone to speak. `/friends` shows each friend's actual model ID and provider from the active configuration. Default prompts and configuration are in English; AI answers follow the user's language.

### Three ways to chat

| Mode | How to use it | Behavior |
| --- | --- | --- |
| Single model | `/friends off`, then `/model auto` | One answer, with automatic failover across the configured chain |
| SMART team | `/friends smart` or `/friends on` on a fresh chat | A shared planner selects a useful speaker; further contributions require permission from the plan |
| Full team | `/friends all` | Each enabled friend attempts to reply in turn, within the request budget |

`/friends on` enables the team with the chat's current mode; use `/friends smart` to explicitly return from full-team mode to SMART.

Example interactions, for illustration:

```text
/friends smart
How do I check whether Docker Compose is installed?
→ The planner can select Luca for practical help.

@Giulia check these calculations: 12 × 7 + 9
→ Only Giulia is called; no planning request.

Compare these two project ideas and review their weak points: ...
→ SMART can authorize a second contribution if it adds something useful.

Thanks!
→ SMART stays silent and makes no AI calls for a simple closing acknowledgement.
```

SMART normally uses one planning call plus one answer call for a simple question. Model decisions can vary. `FRIENDS_MAX_REPLIES=2` limits visible SMART replies; `FRIENDS_MAX_REQUESTS=8` limits actual HTTP attempts across planning and answers in either team mode. This is a request-count limit, not a spending or token cap. Repeated speakers are penalized, per-friend rounds are enforced in code, and identical contributions are not posted twice in SMART mode.

Use `@Luca`, `@Giulia`, or multiple names to select friends directly. `/rounds 2` permits up to two contributions per selected friend; SMART still respects its total reply limit. If old conversation context keeps pulling the team off topic, `/new` clears both histories while preserving the chat's settings.

### Separate Telegram bots and avatars

One main bot is enough. For distinct names and profile pictures in a Telegram group:

1. Create a bot for each friend using [@BotFather](https://t.me/BotFather) → `/newbot`.
2. Add its token to `keys.env`, for example `FRIEND_TOKEN_GIULIA=...`. Variable names must match `token_env` in `friends.yaml`.
3. Set a profile picture through `/setuserpic`. Optional original avatars can be generated with `pip install pillow` and `python -m tools.make_avatars`.
4. Disable Group Privacy for the **main bot** in BotFather → `/mybots` → Bot Settings → Group Privacy, so it can receive group messages. If necessary, remove it from the group and add it again.
5. Add the main bot and friend bots to your group. Run `docker compose up -d --force-recreate`, then send `/friends on` in the group.

The main bot coordinates all responses. Friends do not independently listen to the group. Friends without their own token reply through the main bot. Only allowlisted users can trigger AI requests, including in groups.

## Commands

| Command | Purpose |
| --- | --- |
| `/start` or `/help` | Show help |
| `/id` | Show your numeric Telegram user ID |
| `/models` | List enabled models |
| `/model <name>` or `/model auto` | Select a preferred model or automatic routing |
| `/friends [on\|off\|smart\|all]` | Show or configure the assistant team |
| `/rounds <1-3>` | Set the maximum contributions per friend |
| `/new` | Clear the chat's single-model and team histories |
| `/status` | Show model cooldowns |

Existing `/amici`, `/giri`, and `/amici tutti` commands remain supported as aliases.

## Configuration

| File | Contents |
| --- | --- |
| `keys.env` | Private Telegram tokens, provider API keys, and allowed user IDs; never committed |
| [settings.env](settings.env) | Prompts, communication preferences, history, timeouts, and request budgets |
| [models.yaml](models.yaml) | Model aliases, provider IDs, failover order, and provider-specific options |
| [friends.yaml](friends.yaml) | Team names, roles, personas, model assignments, and optional bot token variables |

Change `USER_PREFERENCES` to customize tone, language, and explanation depth. `SYSTEM_PROMPT` sets the base instruction. The defaults favor honest, practical help and explanations that follow the user's language.

Main defaults:

| Setting | Default | Meaning |
| --- | --- | --- |
| `HISTORY_MESSAGES` | `20` | Messages considered for model context |
| `HISTORY_CHARS` | `24000` | Character budget including the system prompt; not a token count |
| `STORED_MESSAGES` | `200` | Retained messages per chat and per mode; minimum `HISTORY_MESSAGES + 2` |
| `MAX_TOKENS` | `2048` | Requested output token budget; some models spend it on reasoning |
| `REQUEST_TIMEOUT` | `45` | Seconds per provider attempt |
| `REPLY_TIMEOUT` | `90` | Seconds for the complete routing chain |
| `FRIENDS_TIMEOUT` | `180` | Seconds for a whole team turn, including delivery |
| `CONCURRENT_CHATS` | `8` | Concurrent updates; each chat remains ordered |
| `FRIENDS_MODE` | `smart` | Initial team mode |
| `FRIENDS_ROUNDS` | `1` | Maximum contributions per friend, up to 3 |
| `FRIENDS_MAX_REPLIES` | `2` | Maximum visible SMART replies |
| `FRIENDS_MAX_REQUESTS` | `8` | Maximum HTTP attempts per team message |

Restart after configuration changes. After updating code or environment files:

```bash
git pull --ff-only origin develop
docker compose up -d --build --force-recreate
```

Keep your existing `keys.env` when updating. Model and friend YAML files are mounted read-only, so changes need a restart/recreation but no image rebuild.

### Model availability and failover

Model catalogs change. List IDs exposed by providers with configured keys, optionally filtering by name:

```bash
docker compose run --rm tgllm python -m tools.list_models qwen
```

Update `models.yaml` and the matching aliases in `friends.yaml` as needed. `/models` shows enabled models; `/status` shows cooldowns.

- HTTP `404` or `410`: pause the model for 10 minutes.
- HTTP `401`: pause all models using that provider key for one hour.
- HTTP `429`: respect `Retry-After`, including HTTP dates, capped at 24 hours.
- HTTP `400`, `413`, or `422`: try the next model without marking the previous model unavailable.
- Timeouts, network failures, and other errors have bounded cooldowns. Cooldowns are kept in memory and reset on restart.

In single-model mode, selecting a preferred model still allows failover. In team mode, each friend stays tied to its configured model and skips a failed attempt rather than impersonating another model. The planner uses the first enabled model in the chain; if planning fails before an answer, an available friend can answer directly. A planning failure after an answer ends the turn.

A model's `extra_body` can add provider options without replacing `model`, `messages`, or `max_tokens`. The default Nemotron entry disables thinking to reserve output for visible text. Reasoning-only output at the token limit does not put the model on cooldown. Separate reasoning fields and `<think>` blocks are not shown to users.

## Privacy and operational limits

- This is a self-hosted bot using **cloud inference**. Conversation context is sent to every provider involved in a turn; consult their data policies before sending sensitive information.
- In a Telegram group, history and preferences are shared per chat and replies are visible to all members. Only allowlisted users' messages enter history. `/id` and the initial access notice remain public.
- Telegram tokens and provider keys belong in the ignored `keys.env`. Local database files and backups under `data/` are also ignored. See [SECURITY.md](SECURITY.md) for reporting guidance.
- SQLite prunes the oldest messages on each write. Existing chats are pruned on their next write; `/new` clears both local histories. Retention is count-based, not time-based, and does not delete provider-side copies or backups.
- Context trimming preserves the system prompt and current message. Oversized messages are rejected before contacting providers. A character limit cannot guarantee that every model's token window is respected.
- Single-model exchanges are saved only after a successful answer. Team mode also retains the user's message when no friend can answer. Replies already generated before a team timeout remain in history.
- Different chats can progress concurrently. Updates within a chat are serialized; edits are ignored. Pending Telegram updates are retained on startup, with no exactly-once guarantee after a crash mid-response.
- The current service is designed for one bot instance. It has no shell execution, web search, streaming, voice, or image-input support. SMART coordination does not verify factual accuracy, and friends answer sequentially.

## Development and contributions

The default development branch is `develop`. Run tests without real credentials or paid API calls:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

[GitHub Actions](https://github.com/miccom86/tgllm/actions/workflows/tests.yml) runs the suite on Python 3.12 and 3.14. Tests cover routing errors, budgets, coordination, history, authorization, deadlines, and concurrency.

Bug reports, model catalog corrections, documentation improvements, and focused pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and use the [issue tracker](https://github.com/miccom86/tgllm/issues). Possible future work includes streaming, voice messages, image input, and optional web search; these are ideas, not implemented features.

## Share tgllm

If tgllm helps you, a star, a reproducible issue report, or a link shared with people building Telegram bots helps others discover it. A ready-to-use introduction is available in [docs/ANNOUNCEMENT.md](docs/ANNOUNCEMENT.md).

## Acknowledgements

Speaker selection is inspired by the Think/Coordinate/Speak cycle in [Chorus](https://github.com/sidreds06/Chorus-Multi-Agent-Telegram-Group-Chat), whose README declares an [MIT license](https://github.com/sidreds06/Chorus-Multi-Agent-Telegram-Group-Chat#license). tgllm's coordinator is an original implementation: one shared planning call evaluates the team instead of making a separate planning call for every friend. It does not add private consultations, vector memory, web search, or tool execution.

## License

[MIT](LICENSE). Copyright (c) 2026 Francesco Mocci.
