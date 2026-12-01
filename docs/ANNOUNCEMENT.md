# Introducing tgllm

**Your AI team, inside Telegram.**

tgllm is a self-hosted Python bot that connects Telegram to Groq, NVIDIA NIM, OpenRouter, and Google Gemini. Start with one provider key, use automatic failover in single-model chat, or switch to a team of assistants with distinct roles.

SMART mode selects who should answer instead of requiring everyone to speak. Direct `@mentions` skip the planner, and a per-message budget counts planning calls, failed requests, and answer attempts.

- Docker Compose setup; no local GPU required.
- Editable roles, prompts, models, and communication preferences.
- Optional separate Telegram bots and avatars for each teammate.
- SQLite history, an explicit user allowlist, and automated tests.
- MIT licensed. Copyright (c) 2026 Francesco Mocci.

Bring your own API keys. Provider quotas and pricing apply; free tiers may be available. The bot uses cloud inference and currently supports text, without web search or tool execution.

Try it, report an issue, or contribute:

https://github.com/miccom86/tgllm

Suggested short introduction:

> I built tgllm: a self-hosted Telegram AI bot with multiple providers, automatic failover, and a small assistant team. SMART mode selects useful speakers, with a request budget that includes planning and failures. Python + Docker Compose, MIT licensed. Feedback and contributions welcome: https://github.com/miccom86/tgllm
