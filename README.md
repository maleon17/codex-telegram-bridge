<div align="center">

# Codex Telegram Bridge

**A persistent Codex session on your server, driven from a Telegram chat.**

[Install](#install-in-three-steps) · [Commands](#commands) · [Several users](#letting-other-people-in) · [With other Telegram AI parts](#together-with-the-rest-of-telegram-ai) · [Troubleshooting](#troubleshooting)

Part of **[Telegram AI](https://github.com/maleon17/telegram-ai)** — Claude Code and Codex from Telegram, on your own subscription.

</div>

---

You write to a bot; Codex works on the machine where your projects live — with its shell, files and tools — and reports back in the chat. It runs on your ChatGPT/Codex subscription through the official Codex CLI, not on a metered API key.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <img alt="You and the people you let in chat with the bot; the Codex Telegram Bridge on your server keeps one Codex App Server per user, each with its own login, working in your repos, shell and files, and steers running turns mid-flight; optionally it delegates to the Claude bridge and acts in your Telegram account through your userbot." src="docs/architecture-light.svg" width="860">
</picture>

Unlike wrappers that start a fresh `codex exec` for every message, each user gets a long-lived Codex App Server, so conversations are real, resumable threads.

## What you get

- **Real sessions** — `/new`, `/sessions`, `/resume`; threads survive restarts.
- **Readable session titles** — `/sessions` shows thread names and recent prompts; answers show the session number beside token usage. Codex can update the current title through `rename_session` when the file exchange MCP is installed.
- **Watch it work** — a live progress card while Codex works, then the answer as a normal message.
- **Steer mid-turn** — a message sent while Codex is busy is added to the running turn, not queued.
- **Stop and compact** — `/stop` interrupts the turn for real, `/compact` shrinks a long thread.
- **Control from the phone** — model, reasoning effort, sandbox and working folder per user.
- **Files both ways** — send photos and documents in; Codex sends results back as attachments.
- **Audio and video** — voice messages and audio are transcribed with Gemini when `GEMINI_API_KEY` is set, falling back to installed `faster-whisper`. Videos are downloaded like documents, with their path, audio transcript and an `ffmpeg` frame extraction hint passed to Codex. Video audio is processed in ten-minute chunks; local-only transcription covers the first 20 minutes. `GEMINI_MODEL` optionally selects the Gemini model.
- **Your subscription, your limits** — `/usage` shows tokens, context and plan limits with reset times.
- **Several users, separate Codex data** — each with their own Codex account, threads and limits. Unix account isolation requires the tenant mode below.
- **Safe operations** — restarts wait for running answers; `/update` updates from Git.
- **No extra dependencies** — the bot itself uses only Python's standard library.

## Install in three steps

**You need:** a Linux server with `systemd` and Python 3.10+, the [Codex CLI](https://developers.openai.com/codex/cli/), and a bot token from BotFather. Use a Telegram ID lookup bot to find your numeric ID.

**1. Log in to Codex** as the Linux user that will run the bot:

```bash
codex login
```

**2. Install the bot:**

```bash
git clone https://github.com/maleon17/codex-telegram-bridge.git ~/.codex-telegram-bridge
cd ~/.codex-telegram-bridge
./setup.sh
```

The installer checks your bot token with Telegram, then asks for your Telegram ID, a default working folder, the sandbox level and a service name. It installs and starts a systemd service; the token is stored in `.env` (mode `600`), never in the unit file.

**3. Say hello.** Send any message to your bot. If something stays silent, run `./doctor.sh`.

> **Sandbox levels:** `read-only` · `workspace-write` (can change files only in the working folder) · `danger-full-access` (everything the service's Linux user can do). Pick the narrowest that does the job — you can change it later per chat with `/mode`.

## Commands

| Command | What it does |
|---|---|
| `/new` | Start a new thread |
| `/sessions` · `/resume <id>` | List recent threads · continue one (full ID or unique prefix) |
| `/status` | Thread, account, model, sandbox, working folder, busy state |
| `/stop` | Interrupt the running turn |
| `/compact` | Compact the current thread's context |
| `/usage` | Tokens, context size, subscription limits and reset times |
| `/model [id]` · `/effort [level]` | Show or choose the model · reasoning effort |
| `/mode read-only\|workspace-write\|full` | Choose the sandbox |
| `/workspace <path>\|default` | Choose the working folder |
| `/language en\|ru\|uk\|kk\|de` | Interface and persona language for this chat |
| `/persona` · `/persona reset` | Show or reset this chat's persona |
| `/account` · `/login` | Show · connect this chat's Codex account |
| `/restart` · `/update` | Owner only: safe restart · update from Git and restart |

New chats use the owner's current interface language, or English if the owner has not chosen one. A chat's own `/language` choice stays in effect.

## Letting other people in

The bot reads enabled people from the shared `people.json` registry when it exists (`BRIDGE_PEOPLE_FILE` overrides its path). It reads `whitelist.txt` (one ID per line or comma-separated) only when that registry is absent; the owner remains allowed. Access changes do not require a restart. This bot has no `/whitelist` command: manage the shared registry through the Claude bridge or an administrator. On their first message the bot walks people through Codex's own device-code login; nobody ever pastes credentials into the chat.

Every additional user gets a separate Codex account, App Server, threads, limits and settings under `accounts/<telegram_id>/`. Removing an ID blocks new messages; their data stays on disk until you delete it.

> **Security:** by default, `danger-full-access` lets every whitelisted user act as the service's Linux user. The optional Unix tenant mode below runs selected users under separate accounts.

### Optional Unix tenant mode

The code defaults to `BRIDGE_ISOLATION=off`. With the root-owned `tenant-provision` and `tenant-run` helpers (installed by the opt-in installer in the [core repository](https://github.com/maleon17/telegram-ai-core/tree/main/isolation), see its README), `setup.sh` offers to enable isolation when it finds the helpers. The default answer is no; accepting writes `BRIDGE_ISOLATION=on` and `BRIDGE_ISOLATE_OWNER=on`. Before accepting, confirm that the owner ID appears as an administrator in `tenant-role list` and prepare the owner's Codex data as described below. If `/var/lib/telegram-ai` exists, it needs mode `0711` so tenants and the relay can traverse it (`chmod 0711 /var/lib/telegram-ai`). Enabled people in the shared registry are then isolated by default. The owner remains under the service account unless `BRIDGE_ISOLATE_OWNER=on` is also set; the code default is `off`. `ISOLATED_TENANTS` adds IDs to the isolation list and remains the only source without the registry. `BRIDGE_ISOLATION_EXEMPT` is a comma-separated emergency exemption list, including for the owner. The bridge provisions selected tenants and launches their Codex App Servers through `sudo -n tenant-run` as the tenant's Unix user. If a helper refuses, the request stops and the user receives an error; the bridge does not start Codex under its own account. `BRIDGE_TENANT_PROVISION` and `BRIDGE_TENANT_RUN` override helper paths for testing.

An isolated tenant's working directory is under its `workspace/`; `/workspace` stores a relative path there. The bridge does not open the tenant's Codex home for account status or sessions: account and limit requests, and `thread/list` for `/sessions` and `/resume`, go through that tenant's App Server. The delegate (the owner's included) runs under the same Unix user with `--kind main --product delegate` and a separate `.codex-delegate` home.

The bridge keeps its persona and MCP policy in `tenant_control/<tenant>/` (private to the bridge; `BRIDGE_TENANT_CONTROL_DIR` can relocate it). Delegate policy is in the `delegate/` subdirectory. On each App Server launch the bridge restores copies in the tenant's exchange directory (`persona.md` / `mcp.json` for the main runtime; `persona.delegate.md` / `mcp.delegate.json` for the delegate) and supplies the persona as App Server `developerInstructions`. The bridge passes its isolated MCP allowlist using `-c` (together with `features.apps=false`, which turns off the built-in ChatGPT connectors server `codex_apps` that otherwise loads with any ChatGPT login) and checks the effective server names, commands, arguments, environment and tool timeout before and after App Server initialization.

An isolated tenant whose provision response has `role: "admin"` can receive direct MCP servers. Put bridge-owned, mode `0600` definitions in `mcp_servers.json` beside `bot.py`, using the Claude bridge schema (`type: "stdio"` with an absolute command, string args/env; or `type: "http"` with an HTTP(S) URL and string headers). Grant a server in mode `0600` `tenant_control/<id>/mcp_grants.json` with `{"servers":{"server-name":{"direct":true}}}`. The bridge passes only validated direct grants to Codex; other grants are not enabled by this feature. An unreachable HTTP endpoint is omitted for that start after a short TCP check. Existing isolated MCP restrictions still apply to all other servers.

Before enabling owner isolation, copy the owner's Codex data with `tools/migrate_owner_codex.py --tenant-id ID --source /path/to/old/.codex --map-path /old/project=/tenant/workspace/project`. The default is a dry run. `--execute` requires root and copies rollouts, SQLite state, `auth.json` and `config.toml` into the provisioned tenant's `.codex-bridge`; repeat `--map-path` for each project. It rewrites paths, verifies copied hashes and SQLite integrity, and refuses existing destination files unless `--force` is given. The copied auth file is mode `0600`; MCP entries in the copied config are removed because isolated MCPs come from bridge grants. Stop the relevant Codex processes before executing the copy, then enable `BRIDGE_ISOLATE_OWNER=on` on a later service start.

Isolated tenants exchange files through `.exchange/`: Telegram attachments are saved to `inbox/` with unique safe names and retained for up to 24 hours within a 500 MB total limit. The `send-telegram-file` MCP tool puts requests in `queue/` for files under `outbox/`; the bridge checks and copies each file before sending it to that tenant's chat and writes the answer to `result/`. Requests are limited to 64 KB, captions to 1,024 characters, and uploads to `FILE_SEND_MAX_BYTES` (50 MB by default, or 2,000 MB with a local Bot API). Install `codex_send_telegram_file_mcp.py` in the root-owned MCP directory, `/opt/telegram-ai/mcp/` by default; `BRIDGE_ISOLATED_MCP_DIR` selects another directory. If the script is absent, the isolated file tool is disabled. Existing nonisolated file handling is unchanged.

When the Claude bridge is present, install `delegate_to_claude_exchange_mcp.py` in that same root-owned MCP directory to enable delegation for isolated tenants. Its tool writes `delegate-<uuid>.json` requests into the shared exchange `queue/`; a bridge worker validates each request, forwards it through the existing Claude bridge delegation queue, and writes the answer into `result/`. Each tenant may have one delegation pending at a time. File-send requests use `<uuid>.json`, so the two workers leave each other's requests untouched. If the peer bridge or MCP script is absent, isolated delegation is disabled. Existing nonisolated delegation is unchanged.

## Together with the rest of Telegram AI

The bot is complete on its own. When other parts of [Telegram AI](https://github.com/maleon17/telegram-ai) are installed **on the same server**, they find each other automatically (each `setup.sh` records itself in a small registry under `~/.config/telegram-ai/`):

| Installed alongside | What it adds |
|---|---|
| **[Claude Telegram Bridge](https://github.com/maleon17/claude-telegram-bridge)** | Codex gets a `delegate_to_claude` tool: ask it to "check this with Claude", and it hands the task to Claude for the same Telegram user, waits for the answer and continues with it. That user needs an account on the Claude bot too. |
| **[CodexAsk](https://github.com/maleon17/codex-ask)** / **[ClaudeAsk](https://github.com/maleon17/claude-ask)** | If you own a userbot instance, Codex in *your* chat can act in your Telegram account: send messages, read a chat's history, manage groups and triggers. Nobody gets another person's account. The userbot assistant can also hand tasks to this bot and get the answer back. |

Changes in who owns which userbot are picked up on the next restart.

For delegation from a relay running under a separate Unix user, set `BRIDGE_DELEGATE_DIR` to an absolute path. `setup.sh` sets it when the shared directory exists and the bot's service user belongs to `telegram-relay`. The relay writes `<dir>/queue/<uuid>.json` with `chat_id` and `text`; the bot writes acceptance results to `<dir>/result/<uuid>.json` and accepted turns' final answers to `<dir>/final/<uuid>.json`. The relay reads the final answer from `final`, using the `final.path`, `after_ts` and `consume` fields in the acceptance result. The relay must create `queue/`, `result/` and `final/` before the bot starts; the bot does not create them. Use a relay-owned shared directory and subdirectories with group `telegram-relay` and mode `2770`, and add the bot's service user to that group. Result and final files are mode `0660`; files older than one hour are removed from those two directories. The local delegation directories keep working in every case, because the peer bridge uses them.

## Troubleshooting

| Symptom | What to check |
|---|---|
| The bot is silent | `./doctor.sh`, then `journalctl -u codex-telegram-bot -f`. Make sure no other process uses the same token. |
| "Not logged in" for the owner | `codex login status` as the service's Linux user |
| Another user cannot run Codex | `/account` in their chat, then `/login` again |
| A bubblewrap warning in the log | Harmless: Codex falls back to its bundled copy. Installing the distro package silences it. |
| "Limit reached" | `/usage` shows when the window resets |

## Operations

```bash
systemctl status codex-telegram-bot    # is it running?
journalctl -u codex-telegram-bot -f    # live log
./doctor.sh                            # health check
./request-restart                      # restart once current answers are delivered
./update.sh                            # update from Git (then ./request-restart)
```

`/update` does the same from Telegram and restarts by itself.

<details>
<summary><b>Large files: optional local Bot API server</b></summary>

Telegram's cloud Bot API limits bots to 20 MB downloads and 50 MB uploads. `setup.sh` can optionally build Telegram's official [`telegram-bot-api --local`](https://github.com/tdlib/telegram-bot-api) server (loopback only, shared by all bots on the machine), which lifts the download limit and allows uploads up to 2,000 MB. Leave the question empty to keep using the cloud API.

The installer builds a pinned official revision, keeps `api_id`/`api_hash` (from [my.telegram.org](https://my.telegram.org)) only in a mode-`600` file, and adds a daily cleanup timer. Preview it without changing anything:

```bash
scripts/install-local-bot-api.sh --dry-run
```

Overridable before running: `TELEGRAM_BOT_API_UNIT` (default `telegram-bot-api`), `TELEGRAM_BOT_API_PORT` (`8081`), `TELEGRAM_BOT_API_DIR`, `TELEGRAM_BOT_API_ENV_FILE`, `TELEGRAM_BOT_API_BIN`, `TELEGRAM_BOT_API_REF`, `TELEGRAM_BOT_API_RETENTION_DAYS` (`7`).

Switching logs the bot out of the cloud API (Telegram's `logOut`), which cannot be undone for about 10 minutes. To go back: log the bot out through the local API, stop it, wait ~10 minutes, remove `TELEGRAM_API_URL` from `.env`, start it again. Never put the bot token on a command line.

</details>

<details>
<summary><b>Delegating from scripts (<code>bridge_exec.py</code>)</b></summary>

`bridge_exec.py "<task>"` gives a task to the running bot without going through Telegram and prints the final answer — handy for other agents or cron jobs on the same server. Owner only. Options: `--workspace`, `--resume <thread>`, `--model`, `--effort`, `--timeout`, `--env KEY=VALUE` (a secret for this one turn only). The answer also appears in your chat, with a note on how to return to your own thread.

</details>

<details>
<summary><b>Manual install, files and settings</b></summary>

Run `codex login` as the Linux user that will run the service, then create `.env` with mode `600`:

```dotenv
TELEGRAM_BOT_TOKEN=123456:replace_me
OWNER_ID=123456789
CODEX_CWD=/path/to/workspace
CODEX_SANDBOX=workspace-write
CODEX_BOT_STATE_FILE=/absolute/path/state.json
CODEX_BOT_WHITELIST_FILE=/absolute/path/whitelist.txt
BRIDGE_PEOPLE_FILE=/absolute/path/people.json
BRIDGE_ISOLATION=off
BRIDGE_ISOLATE_OWNER=off
BRIDGE_ISOLATION_EXEMPT=
ISOLATED_TENANTS=
CODEX_BOT_ACCOUNTS_DIR=/absolute/path/accounts
CODEX_BOT_RESTART_FILE=/absolute/path/restart.request
```

Copy `codex-telegram-bot.service.example` to `/etc/systemd/system/codex-telegram-bot.service`, replace `__USER__`, `__HOME__` and `__INSTALL_DIR__`, then `sudo systemctl daemon-reload && sudo systemctl enable --now codex-telegram-bot`.

Runtime files (all git-ignored; treat `.env` and `accounts/` as secrets, stop the service before backing them up):

| Path | Purpose |
|---|---|
| `.env` | Bot token and settings |
| `state.json` | Thread IDs, preferences, usage |
| `whitelist.txt` | Allowed Telegram users when no shared registry is present |
| `accounts/` | Per-user Codex homes |

Optional `.env` keys: `TELEGRAM_API_URL` (local Bot API), `CLAUDE_TELEGRAM_BRIDGE_DIR` (if the Claude bridge is not found automatically), `BRIDGE_PEOPLE_FILE` (shared people registry; default `/var/lib/telegram-people/people.json`), `BRIDGE_ISOLATION` (code default `off`), `BRIDGE_ISOLATE_OWNER` (code default `off`), `BRIDGE_DELEGATE_DIR` (shared relay delegation directory), `INCOMING_FILE_MAX_BYTES`, `FILE_SEND_MAX_BYTES`, `GEMINI_API_KEY` (speech transcription), `GEMINI_MODEL` (optional Gemini model; defaults to `gemini-3.5-flash-lite`).

Unattended install: `BOT_TOKEN`, `OWNER_ID`, `CODEX_CWD`, `CODEX_SANDBOX`, `SERVICE_NAME`, `LOCAL_BOT_API_SETUP=y|n` and `ENABLE_ISOLATION=y|n` answer the setup questions. Without a terminal, isolation stays off unless `ENABLE_ISOLATION=y` is set. `TENANT_HELPER_DIR` overrides helper detection (default `/usr/local/sbin`); `RELAY_BRIDGE_DIR` overrides the shared Codex relay directory (default `/var/lib/telegram-ai/relay/_bridge/codex`).

Tests: `TELEGRAM_BOT_TOKEN=000000:test OWNER_ID=1 python3 -m unittest discover -s tests`.

</details>

## License

MIT, see [LICENSE](LICENSE). `telegram_format.py` is adapted from [hermes-agent](https://github.com/NousResearch/hermes-agent) (MIT).
