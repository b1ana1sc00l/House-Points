# The House Cup

A Harry Potter-inspired Discord bot for house sorting and house points.

## Features

- `/sort` — sort yourself or a selected server member using recent messages from readable channels and accessible threads.
- `/sortinfo` — view a selected member's saved sorting report.
- `/houseinfo` — view house members and points.
- `/addpoints` and `/removepoints` — add or remove points from exactly one member or house; reason is optional.
- `/house leaderboard` — rank the four houses by points.
- `/user leaderboard` — rank members by personal points.
- Natural-language point instructions in ordinary messages by authorised staff, with or without a member mention.
- SQLite persistence for assignments, reports, points, point history and duplicate-message protection.
- Manual house-role changes synchronise the saved house assignment.
- HTTP health endpoint for hosting platforms.

## Requirements

- Python 3.11
- Discord application and bot token
- Groq API key with access to `openai/gpt-oss-20b`
- Host with persistent disk storage

## Discord developer setup

Enable these privileged gateway intents in the Discord Developer Portal:
- Server Members Intent
- Message Content Intent

Invite the bot with the `bot` and `applications.commands` scopes. It needs:
- View Channels
- Read Message History
- Send Messages
- Embed Links
- Manage Roles

Create four server roles named exactly `Gryffindor`, `Hufflepuff`, `Ravenclaw`, and `Slytherin`. Move the bot's role above the house roles.

Point management is available to the server owner and members with one of these staff roles (role-name comparison ignores case and mathematical Unicode styling):
- Councillor
- Keeper
- Minister For Magic
- Elder
- Wundersmith
- Deputy Headmistress

## Environment

Set these variables in the host's environment settings:
- `DISCORD_TOKEN` — required
- `GROQ_API_KEY` — required
- `GUILD_IDS` — optional comma-separated Discord server IDs for fast command sync to multiple servers, e.g. `111111111111111111,222222222222222222`
- `GUILD_ID` — legacy single-server alternative to `GUILD_IDS`
- `DATABASE_PATH` — optional, defaults to `data/house_cup.sqlite3`; use persistent storage
- `HEALTH_HOST` — optional, defaults to `0.0.0.0`
- `HEALTH_PORT` — optional, defaults to `10000`

Startup command:

```bash
pip install -r requirements.txt && python bot.py
```

Never commit tokens, API keys, a real `.env` file, or the database.

## Sorting limitations and privacy

The bot scans server text channels and accessible threads where it has both View Channel and Read Message History permissions. It cannot read DMs, deleted messages, or channels it cannot access. The sorting feature can attempt an assessment with one or more readable, non-empty text messages. A larger history generally provides more balanced evidence. Discord's Message Content Intent must be enabled both in code and in the Developer Portal.

The scanner checks up to 12,000 messages across eligible channels per run and collects up to 1,500 messages from the selected member. The AI assesses a representative sample of up to 500 messages from the stored history. Messages from bots and webhooks are ignored. Channel IDs listed in `SORT_EXCLUDED_CHANNEL_IDS` in `commands.py` are excluded from both new scans and previously stored sorting evidence. Collected message text is sent to Groq to generate the entertainment-only sorting report; the report describes broad patterns rather than quoting individual messages. Tell server members how this feature works before using it. Sorting is fictional entertainment, not a scientific personality assessment.

## Natural-language point changes

Authorised staff can write ordinary, clear instructions in different phrasings, with or without mentioning the target member. The interpreter checks ordinary messages from authorised staff, then validates the proposed action, amount and target. It may occasionally misunderstand a message, so staff should check the confirmation and use slash commands for anything ambiguous. Member matching must be unique; uncertain or ambiguous targets are not changed. Ordinary discussion should not change points.

Because this uses an AI language model, it is not a guarantee that every possible phrasing will be understood. The slash command is the reliable fallback. Natural-language point changes use the same database and audit history as slash commands.

## Points behaviour

- Member awards/deductions change both that member's personal total and their house total.
- Direct house awards/deductions change only the house total.
- Reasons are optional.
- Negative totals are currently allowed.
- Point changes record the acting user's Discord ID, target (if any), amount, reason and timestamp.
- Natural-language point messages are recorded as processed to prevent the same Discord message from being applied twice.
