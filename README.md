# MoiraWeave

[![CI](https://github.com/moiraweave-labs/moiraweave/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/moiraweave-labs/moiraweave/actions/workflows/ci.yml)
[![Release Please](https://github.com/moiraweave-labs/moiraweave/actions/workflows/release.yml/badge.svg?branch=main)](https://github.com/moiraweave-labs/moiraweave/actions/workflows/release.yml)
[![Publish to PyPI](https://github.com/moiraweave-labs/moiraweave/actions/workflows/publish.yml/badge.svg?branch=main)](https://github.com/moiraweave-labs/moiraweave/actions/workflows/publish.yml)
[![Python](https://img.shields.io/badge/python-3.13+-blue.svg)](https://www.python.org/)
[![Docs](https://img.shields.io/badge/docs-live-blue)](https://moiraweave-labs.github.io/moiraweave-docs/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](pyproject.toml)

MoiraWeave gives teams a shared place to run and troubleshoot AI workloads
on their own infrastructure. Use the same API and dashboard to chat with
agents, submit pipeline runs and inspect results.

[Try the demo](#try-the-demo-agent) · [Create a model agent](#create-a-model-agent) · [Read the docs](https://moiraweave-labs.github.io/moiraweave-docs/)

![The agent console showing a two-turn conversation with a local model](assets/conversation.png)

In this session a local model summarizes a batch of jobs and answers a
follow-up question. Each reply links to its own execution record.

## Scope

This repository owns platform runtime capabilities, not customer business logic.

### Included

- `services/`: API gateway, worker, shared runtime package, adapters, and model SDK
- `infra/`: Helm, Kubernetes, kind, and Terraform assets
- `monitoring/`: observability assets and dashboards
- `tests/`: integration and platform-level validation

### Excluded

- customer workload manifests
- customer agent/model internals
- customer environment overlays and secrets
- workload-specific model services in the base runtime compose profile

MoiraWeave manages the control plane around agents: deployment, sessions,
messages, runs, events, cancellation, health, and artifacts. Agent runtimes such
as Hermes, OpenClaw, or LangGraph keep their own reasoning loop, memory, tools,
and configuration semantics.

## Try the demo agent

Use Git, uv and Docker with Compose. The first command replaces an existing
uv tool installation of the CLI. Setup chooses free local ports. The demo
works without a model or provider credentials.

```bash
uv tool install --force --python 3.13 git+https://github.com/moiraweave-labs/moiraweave-cli.git@60015bacf13474d8241f83fa4dbe8d924d9350ba
moira setup my-moiraweave-workspace --defaults
cd my-moiraweave-workspace
docker compose pull api-gateway worker ui
moira up
moira agent chat demo-agent "hello" --watch
```

Open the URL printed by setup (usually [Agents](http://localhost:3000/agents)).
Sign in with `admin` / `demo-password` for local testing. The demo echoes the
message. Choose **Inspect** to see events and the `demo-reply.json` artifact.

For generated replies, [create a model agent](https://moiraweave-labs.github.io/moiraweave-docs/model-agent/).
You can [schedule a follow-up](https://moiraweave-labs.github.io/moiraweave-docs/schedules/)
and check for incidents with `moira schedule check --json`.

Run `moira doctor` to diagnose startup issues. Use `moira down` to stop the
workspace and retain its data. Restart with `moira up`.

Local development auth uses `DEMO_AUTH_ENABLED=true`, `DEMO_USERNAME`,
`DEMO_PASSWORD`, and `DEMO_ROLE` as a bootstrap path. Staging and production
overlays set `DEMO_AUTH_ENABLED=false`; use persistent users there. Admins can
also create persistent users, teams, team
memberships, and hashed API keys through `/auth/users`, `/auth/teams`, and
`/auth/api-keys`. API key secrets are returned once; metadata, team scope,
last-use timestamps, and revocation state stay in Postgres and lifecycle changes
are audited. Static bootstrap keys are still supported through `MOIRA_API_KEYS`
as comma-separated `key:subject:role` entries. Roles are `viewer`, `operator`,
and `admin`. Clients can resolve the active credential through `GET /auth/me`.

Inbound channels use the same authenticated session/run path as the UI. Channel
connectors can call `/v1/channels/{channel}/agents/{name}/messages`; webhook
connectors can use the alias `/v1/webhooks/{channel}/agents/{name}/messages`
with an HMAC-signed body. For team-scoped workloads, include `team_id` in the
signed JSON body so webhook messages inherit that team scope. Bearer channel
requests may also include `team_id`, but it must be visible to the caller.
Deployment views are environment-scoped, and `/v1/environments` summarizes the
environments visible to the current user.

## Create a model agent

Use a gateway, worker and UI with model agent support. Configure one or
both server addresses in the workspace `.env` and restart the gateway
and worker. The two services must see the same URL for each provider.

```dotenv
MOIRA_OLLAMA_URL=http://ollama:11434
# MOIRA_OPENAI_URL=https://api.openai.com/v1
```

The example assumes an existing Ollama server named `ollama` on the worker
network. Use an address the worker can reach. Inside a container, localhost
points to that container. Keep unauthenticated servers on a private network.
For a compatible Chat Completions server, include the API prefix such as
`/v1` and supply `MOIRA_OPENAI_API_KEY` to the worker if required.
Use a secret store for deployments. Local CLI workspaces share their
`.env` across services and include it in offline backups.

1. Sign in as an administrator and open **Agents → New agent**.
2. Choose a provider and select a model. Refresh the list after installing a
   model, or use **Enter ID** if the server does not publish a catalog.
   Add a name and optional system instructions. Never include credentials.
3. Choose **Create agent**, then **Start session**. Send a question and a
   follow-up. **Inspect** shows the run behind each answer.

The gateway reads Ollama's `/api/tags` or the compatible server's `/models`
when an administrator opens the selector. This lists IDs without loading a
model. Some servers also list non-chat models. Use a chat-capable model.
For authenticated catalogs, provide `MOIRA_OPENAI_API_KEY` to the gateway
as well, or use manual entry to keep the key only on the worker.
The first message tests the worker connection and model availability. The worker sends the instructions,
up to 12 previous session messages and the current message to the selected
provider. The gateway stores the agent in PostgreSQL.

### Built-in MCP tools

For a model that supports function calling, select **Use built-in MCP tools**
during agent creation, or send `"mcp_enabled": true` to `POST /v1/model-agents`.
This setting defaults to off. Try asking “Use calculate to multiply 1387 by 642.”
Open **Run details** to verify the call and its status.

The worker starts a private MCP server over standard input and output for
each enabled turn. It offers three read-only tools.

| Tool | Purpose |
| --- | --- |
| `calculate` | Add, subtract, multiply or divide two numbers |
| `days_between` | Count days between two ISO dates, including leap years |
| `utc_now` | Return the current date and time in UTC |

The worker accepts up to four calls per turn and allows ten seconds per
tool. The model receives the results. Tool events record names and success
flags without arguments or results. Chat messages can still contain those
values. For a trusted external server, follow the [inventory walkthrough](examples/mcp/README.md).
Operators configure server addresses and permitted tools. Administrators select
a subset for each agent. The browser only receives server aliases and tool names.

## Ask questions about session documents

Sign in as an administrator and open your own Ollama or OpenAI-compatible
agent session with MCP tools disabled. Select **Document** and choose up to
eight files together. Use unique names and keep the combined text under
32,000 characters. Selecting a replacement set replaces all previous files.

The console reads UTF-8 text, Markdown and PDFs with selectable text.
It extracts PDF text in the browser and sends the file name and extracted
text to the gateway. Each PDF can contain up to 100 pages and weigh up to
10 MB. Unlock protected PDFs and run OCR on scanned pages before attaching.

Ask a question and expand the source below it. Compare the numbered
excerpts with the answer. A citation like `[2]` identifies a section,
not a page number. Models can cite incorrectly.

Each direct or scheduled question sends up to three matching excerpts to
the configured model provider. Use only material you can share with that
provider and anyone who can inspect the run. Removing or replacing a file
preserves prior run inputs, replies and chat history. Start a new session
to ask questions without that history.

The gateway splits text into 900-character sections with 100 characters of
overlap. With `EMBEDDING_MODEL` configured, FastEmbed embeds sections locally
on upload and ranks them against the question by cosine similarity. The
encoder uses the file name without its extension as a title for each section.
Use descriptive names. Reattach older files to include their titles. Choose a
model suited to the language of the documents. Leave the setting empty for
case-insensitive keyword overlap. Replace the file to change retrieval mode.

Use an administrator login token with
`/v1/agents/{name}/sessions/{session_id}/document`. PUT accepts
`{"name":"guide.md","text":"The review window is 14 days."}`.
For multiple files, PUT a single JSON object with a `documents` array.
Pass extracted text for PDFs. For example, use the following payload.

```json
{"documents":[{"name":"guide.md","text":"Review requests on Fridays."},{"name":"policy.pdf","text":"Page 1\nThe review window is 14 days."}]}
```

GET returns a summary with section count, search mode and file names for
multi-file sessions, or null. DELETE removes the full set. The API stores text and vectors in
PostgreSQL and ranks only the session's sections, independently of the
Qdrant search endpoint.

Back up the database and upgrade gateway and worker together. The gateway
or worker applies migration `20261216_0003` on startup.

## Schedule a message

Sign in as an administrator, open your own agent session and select **Schedule**.
Choose a future time and an optional repeat interval. The gateway sends the
message through the normal chat pipeline, with the session history and tools.
Closing the browser has no effect. Keep the gateway and worker running.

Each session has one schedule. Use a login token with
`/v1/agents/{name}/sessions/{session_id}/schedule`. GET returns the schedule
or null. PUT creates, replaces or resumes it with a body like this one.

```json
{"message":"Summarize new activity in this chat.","next_at":"2030-01-02T09:00:00Z","every_minutes":1440}
```

Omit `every_minutes` for one delivery. Intervals are fixed elapsed minutes
(1–525600), so the local hour can change with daylight saving time.
POST to the same path with `/pause` appended to pause. DELETE removes the
schedule. Neither action cancels a message already claimed for delivery.

To resume a paused schedule without resending the message, POST
`{"next_at":"2030-01-03T09:00:00Z"}` to the same path with `/resume` appended.
Choose a future time with an explicit UTC offset. The interval and previous
run stay intact. Missed deliveries are skipped. A second resume returns 409.

After downtime, the gateway sends one overdue message and skips missed repeats.
A completed schedule means the run was queued. Check the run for its result.
If dispatch fails or a gateway stops mid-delivery, check chat history before
saving a new time. The gateway leaves interrupted deliveries in `dispatching`
to avoid automatically sending a duplicate.

**Upgrade** Back up PostgreSQL and stop older gateways and workers before
starting the updated pair. Startup applies migration `20261214_0002`.
Older binaries expect the previous schema revision.

### Monitor scheduled messages

Use an administrator login token to call `GET /v1/schedules`. The response
contains only schedules for sessions owned by the signed-in user. API keys
cannot access the list. Filter by agent name with `agent` (case-insensitive
substring) or use `state` with `active`, `paused`, `dispatching`, `failed`,
`completed`, `attention` or `all`. Pages use `offset` and `limit` (default
25, maximum 100).

Use `GET /v1/schedules/attention` for a lightweight count such as
`{"count":2}`. This endpoint uses the same ownership and authentication
rules as the list. It counts each schedule once and omits message content.

Use `GET /v1/schedules?state=attention` to investigate. The first matching
condition below sets `attention_reason`. Healthy schedules return null.

| Reason | Condition |
| --- | --- |
| `dispatch_failed` | The gateway failed to dispatch the message. |
| `dispatch_stalled` | Delivery has been unconfirmed for over five minutes or has no start time. |
| `overdue` | The next active delivery is more than five minutes late. |
| `queue_stalled` | The last run is still queued more than five minutes after creation. |
| `run_failed` | The last run failed. |
| `run_lost` | The last run was marked lost. |

This view tracks the current schedule and its most recent run. Check
`last_run_status` separately from the schedule state. A recurring schedule
can stay active after a run fails. Use run history for older failures.
Pause applies only to active schedules. If the state changed, the endpoint
returns HTTP 409 so the caller can refresh before taking another action.

## Local development

```bash
uv sync --frozen --all-packages
make ci
```

## Real Agent Certification

Hermes and OpenClaw have optional live-runtime tests. They are skipped in normal
CI and should be run only against runtimes you control:

```bash
MOIRAWEAVE_REAL_AGENT_TESTS=1 \
MOIRAWEAVE_REAL_HERMES_URL=http://localhost:8642 \
MOIRAWEAVE_REAL_OPENCLAW_URL=http://localhost:18789 \
make test-real-agents
```

Turn tests are gated separately because they create real agent work and may call
external providers. Use `MOIRAWEAVE_REAL_HERMES_TURN_TEST=1` or
`MOIRAWEAVE_REAL_OPENCLAW_TURN_TEST=1` when that is intentional.

## CI/CD summary

- `ci.yml`: lint, typecheck, tests, image build and security scan
- `release.yml`: automated release PR/versioning via Release Please; when a
  release is created, it calls the reusable Python package publish workflow
- `publish.yml`: reusable and manual Python package build/publish workflow;
  actual PyPI publishing is opt-in through `PYPI_PUBLISH_ENABLED=true`. Leaving
  that variable disabled does not block the platform images, Helm chart, Compose
  startup, or Kubernetes deployment flow.

## Repository model

`docker-compose.yml` is intentionally generic. Workload-specific runtimes should
be configured in the user workspace, not embedded in the platform runtime.

## Related repositories

- [moiraweave-cli](https://github.com/moiraweave-labs/moiraweave-cli): user-facing CLI
- [moiraweave-ui](https://github.com/moiraweave-labs/moiraweave-ui): Ops dashboard
- [moiraweave-docs](https://github.com/moiraweave-labs/moiraweave-docs): public documentation
- [.github](https://github.com/moiraweave-labs/.github): org-wide standards
