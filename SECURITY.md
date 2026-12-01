# Security

## Protect credentials and conversation data

Store real tokens and keys only in the ignored `keys.env`. Local chat databases and backups belong under the ignored `data/` directory. Do not attach either to issues or pull requests. The example configuration must contain empty credential values.

AI requests and management commands require an ID in `ALLOWED_USER_IDS`. In groups, allowed users share chat history and preferences; all group members can see replies. Conversation context is sent to the configured cloud providers.

If a credential is exposed, revoke it through Telegram BotFather or the relevant provider and replace the local value. Deleting a file or commit alone does not revoke a credential.

## Report a vulnerability

Please do not publish secrets, private conversations, or exploit details in a public issue. If the repository's Security tab offers **Report a vulnerability**, use that private channel. Otherwise, open a minimal issue asking the maintainer to arrange a private reporting channel, without including sensitive details.

Security fixes are developed on `develop`. The project has no guaranteed response time or commercial support commitment.
