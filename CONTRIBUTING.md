# Contributing to tgllm

Thank you for helping improve tgllm. The default development branch and pull request target is `develop`.

## Report a bug

Search [existing issues](https://github.com/miccom86/tgllm/issues) first. Include what you expected, what happened, your Python or Docker version, and reproducible steps. For provider errors, include the provider, model alias/ID, and HTTP status code.

Remove Telegram tokens, API keys, user IDs, personal messages, and other private data before sharing configuration or logs. Never upload `keys.env`, a database, or a recovery backup. Report security issues as described in [SECURITY.md](SECURITY.md).

## Make a change

1. Fork the repository and create a focused branch from `develop`.
2. Use Python 3.12 or newer and install dependencies with `python -m pip install -r requirements.txt`.
3. Keep code comments, documentation, default prompts, and interface text in English. AI responses should continue to follow the user's language.
4. Preserve existing command aliases and configuration compatibility when possible.
5. Run `python -m unittest discover -s tests -v`. Add meaningful regression coverage for behavior changes; use mocked HTTP responses rather than real credentials.
6. Open a pull request against `develop`, explaining the problem, resulting behavior, and relevant validation.

The test suite does not require `keys.env`. If you run the bot manually, copy `keys.env.example` only when you do not already have a private configuration.

## Useful contributions

- Reproducible routing or coordination fixes.
- Model catalog corrections checked against the provider's own catalog.
- Clearer setup instructions and troubleshooting steps.
- Improvements to request budgets, context handling, or Telegram delivery.

Discuss substantial features in an issue before implementing them. Keep provider failures bounded and avoid logging credentials, prompts, or raw provider error bodies.

## License

Contributions are made under the project's [MIT license](LICENSE).
