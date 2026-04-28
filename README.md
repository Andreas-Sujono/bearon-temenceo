# AgentDoggie

Multi-agent Telegram workflow orchestrator. A single Telegram bot routes
messages to a fleet of Nanobot-driven agents (PM, Designer, Engineer, Owner
Summary) and drives them through structured workflows persisted in Postgres.

> Status: Milestones 1–3 implemented (config, DB, coordinator bot, ad-hoc
> Q&A, workflow engine, `/start` `/status` `/cancel`, approve/reject). M4
> resilience and M5 MCP integrations still to come.

---

## Prerequisites

- Python **3.12** (3.11 also works; 3.10+ minimum)
- Docker + Docker Compose (for Postgres and Redis)
- A Telegram bot token (create one with [@BotFather](https://t.me/BotFather))
- An OpenRouter API key (https://openrouter.ai)
- The `nanobot` CLI installed and on your `PATH` — used to run agents
  (the package is pulled in via `requirements.txt` but you may need to
  verify the binary is reachable: `which nanobot`)

---

## 1. Clone & create a virtualenv

```bash
cd doggie-agent

python3 -m venv .venv
source .venv/bin/activate          # on Windows: .venv\Scripts\activate

python -m pip install --upgrade pip
pip install -r requirements.txt
```

---

## 2. Configure secrets

Copy the template and fill in the values:

```bash
cp .env.example .env
$EDITOR .env
```

Required for the bot to start:

| Variable                  | Where to get it                                                  |
| ------------------------- | ---------------------------------------------------------------- |
| `TELEGRAM_BOT_TOKEN`      | [@BotFather](https://t.me/BotFather) → `/newbot`                 |
| `TELEGRAM_GROUP_CHAT_ID`  | Add the bot to a group, then call `getUpdates` or use [@RawDataBot](https://t.me/RawDataBot). It looks like `-1001234567890`. |
| `OWNER_TELEGRAM_USER_ID`  | Your numeric Telegram user id (also from `getUpdates`).          |
| `DB_PASSWORD`             | Pick anything for local dev (e.g. `dev`).                        |
| `OPENROUTER_API_KEY`      | https://openrouter.ai/keys                                       |

Optional (only needed once Milestone 5 MCP wiring lands):
`NOTION_API_KEY`, `NOTION_DATABASE_ID`, `GOOGLE_OAUTH_TOKEN`,
`GOOGLE_DRIVE_FOLDER_ID`, `GITHUB_TOKEN`, `GITHUB_REPO`.

> Tip: turn off privacy mode for the bot in BotFather (`/setprivacy` →
> `Disable`) so it can read group messages that don't directly @-mention it.

### `config.yaml`

The single source of truth for agents and workflows. The defaults are sane;
edit `config.yaml` to:

- Add or remove agents (id, name, model, soul prompt)
- Add GitHub repo aliases/descriptions under `mcp.github.repos`
- Define new workflow templates
- Tune limits (timeouts, max attempts, etc.)

`${VAR}` placeholders in `config.yaml` are expanded from your `.env` at
load time.

### GitHub repo map

`mcp.github.repos` is the repository registry agents use before proposing
branches, issues, or PRs. Keep each entry small and explicit:

- `alias` — short name the owner can mention in chat
- `repo` — canonical `owner/name`
- `description` — what belongs in that repository
- `allowed_agents` — which agents may use it
- `branch_prefix` — prefix for agent-created branches

Leave optional repo env vars blank until you want agents to consider them.

---

## 3. Run it

You have two options.

### Option A — full Docker (recommended)

Brings up Postgres, Redis, and the coordinator. Migrations and seeding run
automatically on container start.

```bash
docker compose up --build
```

The first time, this takes ~1 minute. Subsequent runs are instant. Watch the
logs — you should see `bot_starting` and `bootstrap_complete`.

### Option B — local Python, Dockerised dependencies

Useful for fast iteration without rebuilding the image.

1. Start just Postgres and Redis:

   ```bash
   docker compose up -d postgres redis
   ```

2. Point the coordinator at `localhost` instead of the docker hostname.
   Edit `config.yaml` and change:

   ```yaml
   database:
     url: "postgresql+asyncpg://agentdoggie:${DB_PASSWORD}@localhost:5432/agentdoggie"
   redis:
     url: "redis://localhost:6379/0"
   ```

   Also expose the ports in `docker-compose.yml` (under `postgres:` add
   `ports: ["5432:5432"]`, same for `redis: ["6379:6379"]`).

3. Run migrations + agent dir setup once:

   ```bash
   alembic upgrade head
   python -m scripts.setup
   ```

4. Start the bot:

   ```bash
   python -m src.main
   ```

---

## 4. Try it from Telegram

In your configured group:

```
/help                                        # all commands
/agents                                      # see the four configured agents
/workflows                                   # see workflow templates

@PM what's the best way to scope a v1?       # ad-hoc Q&A (no session created)
@PM plan a feature: dark mode for mobile     # starts a feature_pipeline session
/list                                        # show sessions
/status dark-mode-for-mobile-42              # detailed status
/cancel dark-mode-for-mobile-42              # abort
```

When the workflow hits a step marked `requires_human_approval`, reply
**approve** or **reject** in the chat.

---

## Architecture: Coordinator vs. Nanobot

The whole design rests on a strict separation: **the Coordinator does
orchestration; Nanobot does AI**. We deliberately do not implement any
LLM-calling logic, tool-use loops, or prompt engineering frameworks
ourselves — that's all delegated to Nanobot, which already handles it.

### What the Coordinator owns

Everything *around* the agent:

- **Telegram I/O** — receiving messages, posting replies, formatting
- **Routing** — classifying a message as command / workflow trigger /
  ad-hoc Q&A / approval reply, then deciding *which* agent should answer
- **Workflow state machine** — sequence of steps, "next agent", pause for
  human approval, mark complete
- **Persistence** — sessions, step outputs, conversation log, artifacts
  (Postgres)
- **Session lifecycle** — `/start`, `/status`, `/cancel`, crash recovery
  (M4), `/redo` `/skip` `/reset` (M4)
- **Context assembly** — gathering prior step outputs into a single text
  blob to hand to the next agent

### What Nanobot owns

Everything *inside* a single agent turn:

- Loading the agent's `SOUL.md` as system prompt
- Calling the LLM (via OpenRouter / LiteLLM, configured per-agent in
  `agents/<id>/config.json`)
- Running the **model ↔ tool ↔ model** turn loop until the agent decides
  it's finished
- **MCP tool invocation** — Notion, GitHub, Google Docs (M5). Nanobot
  speaks MCP natively; we just list which servers each agent can reach
  in `mcp_access` in `config.yaml`
- Token accounting, transient retry on LLM errors, output streaming

### How a single step actually executes

```
┌──────────────────┐     1. Telegram message
│   Telegram       │ ─────────────────────────►   Coordinator
│   (group chat)   │ ◄─────────────────────────   posts reply
└──────────────────┘     6. formatted response

                          2. classify + look up session
                          3. build prompt = session context
                             + "your task: <step description>"
                          4. invoke nanobot subprocess
                                          │
                                          ▼
                          ┌─────────────────────────────────┐
                          │ nanobot agent                   │
                          │   -m "<prompt>"                 │
                          │   --config-dir agents/pm/       │
                          │                                 │
                          │ Loads SOUL.md  →  system prompt │
                          │ Loads config.json → model + MCP │
                          │ Runs LLM turn loop:             │
                          │   • LLM responds                │
                          │   • LLM calls MCP tools         │
                          │     (Notion / GitHub / etc.)    │
                          │   • LLM responds with results   │
                          │   • repeat until done           │
                          │ Prints final answer to stdout   │
                          └─────────────────────────────────┘
                                          │
                          5. parse [ARTIFACT:type:url] tags
                             persist response, advance workflow
```

Concretely, `src/agents/worker.py` is **the only file** in the
Coordinator that talks to AI, and it does exactly one thing — run
`nanobot agent -c agents/<id>/config.json -m <prompt>` as a subprocess
and capture stdout. There is no `openai` / `anthropic` SDK import
anywhere in `src/`, on purpose.

### What this means for adding capabilities

| You want to…                        | Where does it go?                                       |
| ----------------------------------- | ------------------------------------------------------- |
| Change an agent's tone / behaviour  | Edit the `soul:` block in `config.yaml`                 |
| Give an agent a new MCP tool        | Add the server name to that agent's `mcp_access` list   |
| Use a different LLM for an agent    | Change the `model:` field in `config.yaml`              |
| Add a new workflow stage            | Add a step to `workflows:` in `config.yaml`             |
| Change how prior context is framed  | Edit `build_agent_context()` in `workflow_engine.py`    |
| Change how artifacts are linked     | Edit `artifact_parser.py` / `formatter.py`              |
| Implement a new tool-use pattern    | **Don't** — push it into Nanobot config or an MCP server |

If you ever feel the urge to write a `for token in stream:` loop in this
repo, stop — it belongs in Nanobot, not here.

### Reliability behavior

- If a Nanobot turn exceeds `limits.agent_timeout_seconds`, the step is marked
  failed and the session is paused.
- If the coordinator process or host restarts, in-memory workflow tasks are
  gone. On boot, previously `active` sessions are marked `paused`; use
  `/resume <session_id>` from the configured Telegram group to continue from
  the current step.
- `awaiting_approval` sessions stay awaiting approval across restarts because
  their state is durable in Postgres.
- If a workflow reaches `limits.max_agent_handoffs_before_owner_review`, the
  coordinator pauses before the next step and asks for owner approval.
- If the whole server loses Postgres volume data, sessions are lost. Keep the
  `pgdata` volume backed up for production use.

---

## Project layout (TL;DR)

```
config.yaml              # the only file you need to edit
.env                     # secrets (gitignored)
docker-compose.yml       # postgres + redis + coordinator
Dockerfile               # python image for the coordinator

src/
  main.py                # entry point
  config.py              # config.yaml loader (Pydantic)
  coordinator/           # Telegram bot, router, commands, workflow engine
  agents/                # nanobot subprocess wrapper, artifact parser
  database/              # SQLAlchemy models, repo helpers, seed
  utils/                 # logger, slug

alembic/                 # migrations
scripts/setup.py         # generates agents/<id>/config.json and workspace prompts
agents/                  # auto-generated nanobot config dirs (gitignored)
```

---

## Common issues

**`nanobot: command not found`**
The agent worker shells out to `nanobot agent ...`. Install it (the
`nanobot-ai` pip package or whatever channel publishes the binary) and
ensure it's on `PATH` inside the venv (or rebuild the Docker image).

**Bot doesn't respond in the group**
Disable privacy mode in BotFather (`/setprivacy` → `Disable`) and confirm
`TELEGRAM_GROUP_CHAT_ID` matches the chat exactly (including the leading `-100…`).

**`environment variable 'X' referenced in config is not set`**
A `${VAR}` in `config.yaml` has no value in `.env`. Fill it in or remove
the reference.

**Migrations fail with `connection refused`**
Postgres isn't ready yet. With `docker compose up`, the healthcheck handles
this; if running locally, wait a few seconds after `docker compose up -d
postgres` before running `alembic upgrade head`.
