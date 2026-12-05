# The House Cup

A Harry Potter-inspired Discord bot for house sorting and house points.

## Features

- `/sort` — sort yourself using recent messages the bot can access.
- `/sortinfo` — view your saved trait scores and checked quote evidence.
- `/houseinfo` — view a house's current points and members.
- `/addpoints` and `/removepoints` — award or deduct member points (which also affect their house) or house-only points.
- `/house leaderboard` — show the house leaderboard.
- `/user leaderboard` — show the member leaderboard.
- `/leaderboard` — combined menu for either leaderboard.
- SQLite persistence for assignments, reports, points and point history.
- Manual house-role changes synchronise the saved house assignment.
- A small HTTP health endpoint for hosting platforms.

## Requirements

- Python 3.10 or newer
- A Discord application and bot token
- A Groq API key with access to `openai/gpt-oss-20b`
- A host with persistent disk storage

## Discord developer setup

In the Discord Developer Portal, enable these privileged gateway intents for the bot:

- **Server Members Intent**
- **Message Content Intent**

Invite the bot with the `bot` and `applications.commands` scopes. It needs:

- View Channels
- Read Message History
- Send Messages
- Embed Links
- Manage Roles

Create four server roles with these exact names: `Gryffindor`, `Hufflepuff`, `Ravenclaw`, and `Slytherin`. Move the bot's role above all four house roles in Server Settings → Roles. The bot cannot manage roles positioned above or equal to its highest role.

For point management, the member must have one of these exact role names, or be the server owner:

- `𝑪𝒐𝒖𝒏𝒄𝒊𝒍𝒍𝒐𝒓`
- `𝑲𝒆𝒆𝒑𝒆𝒓`
- `𝑴𝒊𝒏𝒊𝒔𝒕𝒆𝒓 𝑭𝒐𝒓 𝑴𝒂𝒈𝒊𝒄`
- `𝑬𝒍𝒅𝒆𝒓`
- `𝑾𝒖𝒏𝒅𝒆𝒓𝒔𝒎𝒊𝒕𝒉`
- `𝑫𝒆𝒑𝒖𝒕𝒚 𝑯𝒆𝒂𝒅𝒎𝒊𝒔𝒕𝒓𝒆𝒔𝒔`

## Local setup

1. Clone this repository.
2. Install dependencies: `pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`.
4. Add `DISCORD_TOKEN` and `GROQ_API_KEY` to `.env`.
5. Optionally set `GUILD_ID` to sync commands quickly to one test server.
6. Run: `python bot.py`.

Never commit `.env`, bot tokens, API keys, or the database.

## Quaxly / hosting

Set the environment variables in the host's secret/environment settings rather than uploading a real `.env` file. Use this startup command:

```bash
python bot.py
```

Set `DATABASE_PATH` to a location on a persistent disk. The HTTP health check is available at `/health` on `HEALTH_PORT` (default 10000). A temporary filesystem may lose the database when the service restarts or redeploys.

## Sorting limitations and privacy

The bot sorts the member who runs `/sort`. It scans only server text channels where it has both View Channel and Read Message History permissions, and only messages that are still available in those channels. It cannot read DMs, private messages, deleted messages, or channels it cannot access. At least five messages are required.

Message content is sent to Groq to generate the entertainment-only sorting report. The bot checks each returned evidence quote against the messages it collected and removes quotes that do not match. Do not use this feature if your server members have not been told how it works. The result is a fictional game, not an objective or scientific personality assessment.

## Points behaviour

- Member awards/deductions change both that member's personal total and their house total.
- Direct house awards/deductions change only the house total.
- Negative totals are allowed.
- Every change records the acting user's Discord ID, target (if any), amount, reason and timestamp in SQLite.
