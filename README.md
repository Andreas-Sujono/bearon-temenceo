# Bearon Temenceo

A personal AI agent you chat with on Telegram. It answers, calls tools from the MCP servers you configure, and remembers. There is no agent framework: just a few small Python files.

```
Telegram message -> command, or router -> agent -> LLM <-> tools (MCP + memory) -> Telegram reply
```

| File | Job |
| --- | --- |
| `temenceo.py` | Entry point: reads the config, connects the parts, runs the daily schedules |
| `commands.py` | `/help`, `/credits`, `/agents`, and asking an agent directly |
| `router.py` | Picks the agent for each message |
| `agent.py` | The loop: ask the LLM, run the tools it wants, repeat until it answers |
| `telegram.py` | Channel: message in, reply out |
| `llm.py` | AI chat: messages in, answer out (any OpenAI-compatible API) |
| `mcp_client.py` | Tools from MCP servers |
| `memory.py` | Long-term facts and chat history |

## Setup

You need Python 3.11 or newer, or Docker.

**1. Get the keys**

| What | Where to get it | Name in `.env` |
| --- | --- | --- |
| Telegram bot token | Message [@BotFather](https://t.me/BotFather), send `/newbot` | `TELEGRAM_BOT_TOKEN` |
| Your Telegram user id | Message [@userinfobot](https://t.me/userinfobot) | `OWNER_TELEGRAM_USER_ID` |
| CommandCode API key | Your [Command Code](https://commandcode.ai) account | `COMMANDCODE_API_KEY` |
| Bearon MCP key (`mcp_live_...`) | Bearon console | `BEARON_MCP_API_KEY` |

**2. Create `.env`**

```bash
cp .env.example .env
```

Skip the copy if you already have a `.env`: it would overwrite your keys. Fill in the values from step 1.

**3. Check `config.yaml`**

The defaults work as they are. If you don't want the morning brief, set `schedules: []`.

## Run

Run only one copy per bot, because Telegram allows a single listener.

### With Python

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python temenceo.py
```

Stop it with Ctrl+C. Memory is kept in `data/`.

### With Docker

```bash
docker compose up -d --build     # start, or update after a code change
docker compose logs -f           # watch the logs
docker compose restart           # apply a change in config.yaml or SYSTEM_PROMPT.md
docker compose up -d             # apply a change in .env
docker compose down              # stop
```

Memory is kept in the `temenceo_data` volume. `docker compose down -v` deletes it.

### On a hosting platform (Northflank, Coolify, ...)

1. Deploy the repo with its `Dockerfile`, as one always-on instance. It needs no port.
2. Add every variable from `.env.example` as an environment variable.
3. Add a persistent volume at `/app/data`. Without it, memory and chats are lost on each deploy.
4. Stop any other running copy of the bot.

`config.yaml` and `SYSTEM_PROMPT.md` are part of the image, so redeploy after changing them.

### Check that it works

The log shows `started: llm=...` and `listening as @your_bot`. Open the bot in Telegram, press Start and send a message. The first message also connects the tools, and the log shows `bearon: N tools`.

### If something is wrong

| You see | Do this |
| --- | --- |
| `... is not set in .env` or `... is empty` | Fill in that key in `.env` |
| The bot stays silent, log says `ignored a message from user 123` | Check `OWNER_TELEGRAM_USER_ID`, or add that id to `telegram.allow_from`, and restart |
| `polling failed: ... Conflict` | Another copy of the bot is running; stop it |
| `LLM returned 401` | The LLM API key is wrong |
| `MCP server bearon is not available` | Check its `url` and key; the agent retries on your next message |
| No reply in a group | @mention the bot. For untagged messages, see [Groups](#groups) |

## Config

Everything is in `config.yaml`, which is committed. Secrets are not: write `${NAME}` in `config.yaml` and put the value in `.env`, which is gitignored. Restart after a change.

- **LLM**: `llm.active` picks an entry under `llm.providers`.
- **Tools**: add a server under `mcp_servers` with a `url` and optional `headers`. An optional `tools` list limits which tools the agent sees. Only HTTP servers are supported, not local command (stdio) ones.
- **Who can chat**: `telegram.allow_from`. For groups, see below.
- **Daily tasks**: `schedules`, each with a time, a prompt and the chat that gets the answer.
- **Agents**: `agents`, see below. `SYSTEM_PROMPT.md` holds the rules they all share.

## Commands

These answer right away, without AI:

| Command | What it does |
| --- | --- |
| `/help` | Lists all commands |
| `/credits` | Shows the CommandCode credits and limits left |
| `/agents` | Lists all agents and what they do |

## Agents

Every message first goes to the router: a small, fast LLM call that picks the agent that fits. Each agent has its own instructions and its own conversation. Long-term facts are shared.

| Agent | For |
| --- | --- |
| `general` | Anything that fits no other agent |
| `engineering` | Software and technical questions |
| `marketing` | Website and marketing |
| `sales` | Sales, orders, customers, POS summaries |
| `product` | Feature ideas, priorities, PRDs |

- A follow-up goes back to the agent that was answering.
- `/sales how was today?` asks one agent directly, without the router.
- To change or add an agent, edit `agents` in `config.yaml` and restart. The router uses the `description`, so make it say what the agent is for.

## Groups

The bot always answers an @mention or a reply to one of its messages. For other messages, `telegram.group_reply` decides:

- `auto`: the router also decides whether the message is for the bot at all. If not, the bot stays silent but remembers the message.
- `mention`: untagged messages are ignored.

For `auto`, Telegram must let the bot see untagged messages:

1. In [@BotFather](https://t.me/BotFather), send `/setprivacy`, pick the bot, choose **Disable**.
2. Remove the bot from the group and add it again.

Only people in `telegram.allow_from` are read. Messages from anyone else are ignored, tagged or not.

## Memory

- `data/memory.md`: lasting facts, shared by all chats. The agent adds and removes lines itself; you can edit it too.
- `data/chats/<chat_id>.<agent>.json`: one endless conversation per agent in each chat. Past `limits.compact_after_tokens`, older messages are summarized automatically.
