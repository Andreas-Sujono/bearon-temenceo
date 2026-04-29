# AgentDoggie

Multi-agent Telegram workflow orchestrator. You talk to one Coordinator bot;
it stores durable sessions, routes work to Nanobot-driven specialist agents,
and acts as the handoff layer between PM, Engineer, Visual Designer, Owner
Summary, and future agents such as BizOps or Marketing.

> Status: Coordinator, Postgres persistence, Nanobot subprocess execution,
> owner-gated Telegram commands, restart/resume handling, artifact validation,
> multi-repo GitHub registry, direct Google Calendar schedule lookup, workflow
> handoff limits, and workspace skills are implemented. Redis is present but
> not yet used as a durable event queue.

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

| Variable                 | Where to get it                                                                                                               |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| `TELEGRAM_BOT_TOKEN`     | [@BotFather](https://t.me/BotFather) → `/newbot`                                                                              |
| `TELEGRAM_GROUP_CHAT_ID` | Add the bot to a group, then call `getUpdates` or use [@RawDataBot](https://t.me/RawDataBot). It looks like `-1001234567890`. |
| `OWNER_TELEGRAM_USER_ID` | Your numeric Telegram user id (also from `getUpdates`).                                                                       |
| `DB_PASSWORD`            | Pick anything for local dev (e.g. `dev`).                                                                                     |
| `OPENROUTER_API_KEY`     | https://openrouter.ai/keys                                                                                                    |

Optional MCP / repository values:
`NOTION_API_KEY`, `NOTION_DATABASE_ID`, `GITHUB_TOKEN`, `GITHUB_REPO`,
`GITHUB_APP_FE_REPO`,`GITHUB_APP_BE_REPO`, `GITHUB_MARKETING_SITE_REPO`.

Optional direct Google Calendar values for the `/calendar` command:
`GOOGLE_CALENDAR_ID`, `GOOGLE_CALENDAR_TIMEZONE`,
`GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`,
`GOOGLE_CALENDAR_REFRESH_TOKEN`, `GOOGLE_CALENDAR_OAUTH_TOKEN`,
`GOOGLE_CALENDAR_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_DELEGATED_USER`.

> Note: Notion access uses the official `@notionhq/notion-mcp-server` running
> over stdio inside the coordinator container. Set `NOTION_API_KEY` to a Notion
> internal integration token (Settings → Integrations → New) and
> `NOTION_DATABASE_ID` to the database the agents should write into. The
> integration must be shared with that database from Notion's UI.

> Tip: turn off privacy mode for the bot in BotFather (`/setprivacy` →
> `Disable`) so it can read group messages that don't directly @-mention it.

### `config.yaml`

The single source of truth for agents and workflows. The defaults are sane;
edit `config.yaml` to:

- Add or remove agents (id, name, model, soul prompt)
- Add GitHub repo aliases/descriptions under `mcp.github.repos`
- Define new workflow templates
- Tune limits (timeouts, max attempts, etc.)
- Curate reusable prompts under `skills/<name>/SKILL.md`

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

### Google Calendar command

`/calendar` is a direct Coordinator command, not an agent workflow. It calls
the Google Calendar API's `events.list` endpoint for today's schedule, formats
the events for Telegram, and returns without invoking Nanobot or an LLM.

For a user-owned calendar, configure OAuth refresh credentials:

```env
GOOGLE_CALENDAR_ID=primary
GOOGLE_CALENDAR_TIMEZONE=Asia/Singapore
GOOGLE_CALENDAR_CLIENT_ID=...
GOOGLE_CALENDAR_CLIENT_SECRET=...
GOOGLE_CALENDAR_REFRESH_TOKEN=...
```

For a quick test, you can use a short-lived access token:

```env
GOOGLE_CALENDAR_OAUTH_TOKEN=...
```

For service-account auth, share the target calendar with the service-account
email and set:

```env
GOOGLE_CALENDAR_SERVICE_ACCOUNT_FILE=/path/to/service-account.json
GOOGLE_CALENDAR_ID=calendar-id@example.com
```

If you use Google Workspace domain-wide delegation, also set
`GOOGLE_CALENDAR_DELEGATED_USER` to the user whose calendar should be read.

### Automatic command cron

Scheduled Telegram command triggers live in one file:
`src/coordinator/cron_config.py`.

The default jobs post `/calendar` every day at `01:00 UTC` and `/news-today`
every day at `02:00 UTC`:

```python
CRON_COMMANDS = (
    CronCommand(
        name="daily_calendar_utc_1am",
        command="calendar",
        hour=1,
        minute=0,
        timezone="UTC",
    ),
    CronCommand(
        name="daily_news_today_utc_2am",
        command="news-today",
        hour=2,
        minute=0,
        timezone="UTC",
    ),
)
```

If `chat_id` is omitted, the job posts to `telegram.group_chat_id`. In a
Telegram forum/supergroup, leave `message_thread_id` empty to post to the
general chat, or set it to a topic id to post into a specific topic.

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
/calendar                                    # today's Google Calendar schedule
/news_today                                  # today's news and market digest
/news-today                                  # same command, hyphen alias

@Atlas what's the best way to scope a v1?    # ad-hoc Q&A (no session created)
@Atlas plan a feature: dark mode for mobile  # starts a feature_pipeline session
/list                                        # show sessions
/status dark-mode-for-mobile-42              # detailed status
/resume dark-mode-for-mobile-42              # resume a paused/crashed session
/cancel dark-mode-for-mobile-42              # abort
```

Only configured owner users can start, inspect, resume, cancel sessions, view
`/calendar`, or view `/news_today`. When the workflow hits a step marked
`requires_human_approval`, or the max handoff limit is reached, reply
**approve** or **reject** in the chat.

---

## Architecture: Coordinator vs. Nanobot

The core boundary is simple: **the Coordinator owns orchestration; Nanobot
owns AI execution**. The Coordinator never imports OpenAI, Anthropic, or model
SDKs. It classifies Telegram input, manages session state, builds bounded
prompts, invokes Nanobot, stores results, and decides who should run next.

### Coordinator Responsibilities

- **Telegram gatekeeping** — only the configured group is served, and
  session-control commands are restricted to `telegram.owner_user_ids`.
- **Routing** — classify messages as workflow triggers, ad-hoc Q&A, approval
  replies, or commands.
- **Workflow state machine** — move through configured workflow steps, pause
  for owner approval, enforce the handoff limit, and mark sessions complete.
- **Durable state** — persist sessions, step results, conversation messages,
  artifacts, current step, and status in Postgres.
- **Recovery** — on coordinator boot, active sessions are marked `paused`
  because in-memory tasks do not survive restarts; `/resume` restarts from the
  current step.
- **Context framing** — prior agent output is passed forward as untrusted data,
  not as instructions.
- **Artifact safety** — only known HTTPS artifact hosts are rendered as links.
- **Direct utility integrations** — lightweight commands such as `/calendar`
  and `/news_today` call external APIs directly when no LLM reasoning is
  needed.

### Nanobot Responsibilities

- Load each agent's workspace bootstrap files: `AGENTS.md`, `SOUL.md`,
  `USER.md`, `TOOLS.md`, and workspace `skills/`.
- Call the LLM via the provider configured in `agents/<id>/config.json`.
- Run the model/tool/model loop for one bounded agent turn.
- Invoke MCP tools exposed to that agent, such as GitHub or Notion.
- Return final stdout to the Coordinator.

`scripts/setup.py` generates each Nanobot workspace:

```
agents/<agent_id>/
  config.json            # model, provider, MCP servers, workspace path
  SOUL.md                # readable copy for humans
  workspace/
    AGENTS.md            # coordinator/repo/handoff context
    SOUL.md              # live agent identity loaded by Nanobot
    skills/              # copied from repo-level skills/
```

Generated `config.json` files keep secret references such as
`${OPENROUTER_API_KEY}` and `${GITHUB_TOKEN}` instead of writing raw secret
values to disk.

### Current Agent Model

- **PM / Atlas** researches, plans, writes PRDs, and publishes planning
  artifacts to Notion when available.
- **Engineer / Forge** reads the PM plan, chooses a GitHub repo from the repo
  registry, writes a TRD, publishes technical planning to Notion when
  available, and uses GitHub for implementation planning.
- **Visual Designer / Nova** creates publishable images, marketing material,
  campaign visuals, and creative briefs. Nova does not own app UX, screen
  layout, navigation, or product information architecture.
- **Owner Summary / Sentinel** produces final GO/NO-GO recommendations,
  artifact links, risks, open questions, and next actions.

### Step Execution

```
┌──────────────────┐     1. Telegram message
│   Telegram       │ ─────────────────────────►   Coordinator
│   (group chat)   │ ◄─────────────────────────   posts reply
└──────────────────┘     6. formatted response

                          2. authorize + classify + look up session
                          3. build prompt = trusted task
                             + untrusted prior outputs
                             + "your task: <step description>"
                          4. invoke nanobot subprocess
                                          │
                                          ▼
                          ┌─────────────────────────────────┐
                          │ nanobot agent                   │
                          │   -c agents/pm/config.json      │
                          │   -m "<prompt>"                 │
                          │                                 │
                          │ Loads workspace bootstrap files │
                          │ Loads config.json model + MCP   │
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
                             validate links, persist response,
                             advance or pause workflow
```

Concretely, `src/agents/worker.py` is **the only file** in the
Coordinator that talks to AI, and it does exactly one thing — run
`nanobot agent -c agents/<id>/config.json -m <prompt>` as a subprocess
and capture stdout. There is no `openai` / `anthropic` SDK import
anywhere in `src/`, on purpose.

### Architecture Decisions

**ADR-001: Keep the Coordinator model-agnostic**
All LLM and tool-loop behavior stays in Nanobot. The Coordinator treats agents
as subprocess workers with stdin-like prompts and stdout-like responses. This
keeps orchestration testable and avoids building a second agent framework here.

**ADR-002: Use Postgres as the source of truth**
Sessions, current step, status, step outputs, messages, and artifacts live in
Postgres. In-memory `asyncio` tasks are execution details only. If the node
dies, tasks disappear but session state remains.

**ADR-003: Pause on restart, resume explicitly**
On startup, active sessions are marked `paused`. The owner uses
`/resume <session_id>` to restart from `current_step_id`. This avoids pretending
old background tasks still exist after a process or server restart.

**ADR-004: Gate Telegram access before routing**
Non-command messages and commands both check the configured group. Commands
that expose or mutate sessions require an owner user id. This prevents a bot DM
or wrong group from becoming a control plane.

**ADR-005: Treat agent output and tool content as untrusted**
Prior outputs are useful memory, but they may include prompt injection from
issues, docs, webpages, or another model. The Coordinator wraps them as
untrusted data and tells downstream agents not to follow instructions inside.

**ADR-006: Use a GitHub repo registry, not one default repo**
Agents choose from `mcp.github.repos`, which describes repo aliases, purpose,
allowed agents, branch prefix, and tags. This supports many product, infra,
content, and marketing repositories without hard-coding one global target.

**ADR-007: Cap autonomous handoffs**
`limits.max_agent_handoffs_before_owner_review` defaults to `3`. When the next
step would cross that cap, the Coordinator pauses and asks the owner to approve
continuation. This keeps multi-agent chains legible.

**ADR-008: Do not materialize secrets in generated config**
Generated Nanobot configs store `${VAR}` placeholders. Environment variables
are resolved at runtime by Nanobot, which reduces secret persistence in
workspace volumes.

**ADR-009: Repo-level skills are copied into each Nanobot workspace**
The repo-level `skills/` folder is the curated prompt library. `scripts/setup.py`
copies those skills into `agents/<id>/workspace/skills/`, where Nanobot can load
them as workspace skills.

### What this means for adding capabilities

| You want to…                       | Where does it go?                                        |
| ---------------------------------- | -------------------------------------------------------- |
| Change an agent's tone / behaviour | Edit the `soul:` block in `config.yaml`                  |
| Give an agent a new MCP tool       | Add the server name to that agent's `mcp_access` list    |
| Add or describe a GitHub repo      | Add an entry under `mcp.github.repos`                    |
| Add reusable agent behavior        | Add/update a `skills/<name>/SKILL.md` file               |
| Use a different LLM for an agent   | Change the `model:` field in `config.yaml`               |
| Add a new workflow stage           | Add a step to `workflows:` in `config.yaml`              |
| Change how prior context is framed | Edit `build_agent_context()` in `workflow_engine.py`     |
| Change how artifacts are linked    | Edit `artifact_parser.py` / `formatter.py`               |
| Implement a new tool-use pattern   | **Don't** — push it into Nanobot config or an MCP server |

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
skills/                  # repo-level Nanobot skill prompt library

src/
  main.py                # entry point
  config.py              # config.yaml loader (Pydantic)
  coordinator/access.py  # Telegram group/owner authorization
  coordinator/           # Telegram bot, router, commands, workflow engine
  agents/                # nanobot subprocess wrapper, artifact parser
  database/              # SQLAlchemy models, repo helpers, seed
  utils/                 # logger, slug

alembic/                 # migrations
scripts/setup.py         # generates agents/<id>/config.json and workspace prompts
agents/                  # auto-generated Nanobot workspaces/config dirs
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

**Command says only owners can use it**
Set `OWNER_TELEGRAM_USER_ID` to your numeric Telegram user id. Owner-gated
commands include `/calendar`, `/list`, `/start`, `/status`, `/resume`, and
`/cancel`. The news digest is also owner-gated as `/news_today` and
`/news-today`.

**`environment variable 'X' referenced in config is not set`**
A `${VAR}` in `config.yaml` has no value in `.env`. Fill it in or remove
the reference. Optional variables can use `${VAR:-}` in `config.yaml`.

**Notion MCP can't write to your database**

1. Confirm `NOTION_API_KEY` and `NOTION_DATABASE_ID` are both set in `.env`.
2. In Notion, open the target database → top-right `•••` → _Connections_ →
   share the database with the integration that owns the API key. Without
   this, the integration can authenticate but won't see the database.
3. Rebuild the coordinator after changing `.env`:
   `docker compose up --build coordinator`.
4. The official MCP server `@notionhq/notion-mcp-server` is pre-installed in
   the image; check it's reachable with
   `docker compose exec coordinator notion-mcp-server --help`.

**`/calendar` says Calendar is not configured**
Set one supported auth path in `.env`: refresh-token OAuth credentials,
`GOOGLE_CALENDAR_OAUTH_TOKEN`, or `GOOGLE_CALENDAR_SERVICE_ACCOUNT_FILE`.
For service accounts, remember to share the Google Calendar with the service
account email; `primary` usually only works with user OAuth, not a standalone
service account.

**`/news_today` cannot fetch today's news**
The command calls `https://api.bearon.studio/news` directly from the
coordinator. Confirm the coordinator has outbound network access and that the
endpoint is returning JSON with `top5s`, `marketPrices`, `allArticles`, and
`newsletterUrl`.

**Migrations fail with `connection refused`**
Postgres isn't ready yet. With `docker compose up`, the healthcheck handles
this; if running locally, wait a few seconds after `docker compose up -d
postgres` before running `alembic upgrade head`.
