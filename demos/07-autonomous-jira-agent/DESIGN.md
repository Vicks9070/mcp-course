# Autonomous Jira Triage Agent — Architecture Design

## The Problem

You have Jira, Confluence, Datadog, Splunk, and Cribl MCP servers running locally
in VS Code. When a Jira ticket is created, you want an agent to:

1. Pick it up **automatically** (no human trigger)
2. **Investigate** using Datadog metrics and Splunk logs
3. **Take action** via Cribl if possible, or reference a Confluence runbook
4. **Post findings** as a Jira comment and close/escalate the ticket

Cost constraint: **use GitHub Copilot's LLM** — no separate OpenAI/Anthropic billing.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        YOUR MACHINE                             │
│                                                                 │
│  ┌──────────────┐    webhook     ┌─────────────────────────┐   │
│  │    Jira      │ ─────POST───▶  │  jira_webhook_listener  │   │
│  │  (cloud)     │                │  FastAPI :8765           │   │
│  └──────────────┘                └──────────┬──────────────┘   │
│                                             │ asyncio.Queue     │
│                                             ▼                   │
│                                  ┌─────────────────────────┐   │
│                                  │   autonomous_agent.py   │   │
│                                  │                         │   │
│                                  │  OpenAI Agents SDK      │   │
│                                  │  Model: GitHub Copilot  │◀──┼── GITHUB_TOKEN
│                                  │  (OpenAI-compatible API)│   │   (free LLM)
│                                  └────────────┬────────────┘   │
│                                               │ calls           │
│              ┌────────────────────────────────┼──────────────┐ │
│              │         MCP Servers (stdio)    │              │ │
│              │                                ▼              │ │
│              │   ┌─────────┐  ┌──────────┐  ┌──────────┐   │ │
│              │   │  Jira   │  │Confluence│  │ Datadog  │   │ │
│              │   │  MCP    │  │  MCP     │  │  MCP     │   │ │
│              │   └─────────┘  └──────────┘  └──────────┘   │ │
│              │   ┌─────────┐  ┌──────────┐                  │ │
│              │   │ Splunk  │  │  Cribl   │                  │ │
│              │   │  MCP    │  │  MCP     │                  │ │
│              │   └─────────┘  └──────────┘                  │ │
│              └────────────────────────────────────────────┘ │ │
└─────────────────────────────────────────────────────────────────┘
```

---

## Why GitHub Copilot as the LLM (Free)

GitHub Copilot exposes an **OpenAI-compatible API endpoint**:

```
POST https://api.githubcopilot.com/chat/completions
Authorization: Bearer <GITHUB_TOKEN>
```

- Same JSON format as OpenAI (`messages`, `model`, `tools`, etc.)
- Works directly with the **OpenAI Agents SDK** (just swap the client base_url)
- Free for Copilot Individual/Business/Enterprise subscribers
- No separate API key, no per-token billing

```python
# Swap in autonomous_agent.py — that's the only change needed
copilot_client = AsyncOpenAI(
    base_url="https://api.githubcopilot.com",
    api_key=os.environ["GITHUB_TOKEN"],
)
set_default_openai_client(copilot_client)
```

---

## How the Autonomous Trigger Works

Jira supports **outbound webhooks** natively (no plugin needed):

```
Jira → Project Settings → Webhooks → Create webhook
  URL:    http://<your-ip>:8765/webhook/jira
  Events: Issue → Created
```

When a ticket is created:
1. Jira POSTs a JSON payload to your listener
2. `jira_webhook_listener.py` validates the event type (`jira:issue_created`)
3. Extracts ticket key, summary, description, priority
4. Pushes into an `asyncio.Queue`
5. `autonomous_agent.py` reads from the queue and spawns a task per ticket

This is **fully autonomous** — no polling, no manual trigger.

---

## Agent Investigation Flow

Each ticket goes through 6 steps (enforced in the system prompt):

```
TICKET CREATED
      │
      ▼
[1] jira.get_issue(key)
    → full ticket context
      │
      ▼
[2] datadog.query_metrics + list_monitors + get_events
    → error rate, latency, triggered alerts, deploys
      │
      ▼
[3] splunk.search(SPL query for service + time window)
    → log errors, stack traces, affected hosts
      │
      ▼
[4] confluence.search_pages(error pattern / service)
    → find runbook if it exists
      │
      ▼
[5] TAKE ACTION
    ├── Run Cribl pipeline fix (if applicable)
    └── Follow Confluence runbook steps
      │
      ▼
[6] jira.add_comment(structured findings report)
    jira.transition_issue → "Done" or "Escalate"
```

---

## How It Connects to VS Code Copilot

The `.vscode/mcp.json` file registers all 5 MCP servers with VS Code.
This means:

- **Copilot Agent Mode** (interactive) uses the same servers
- **autonomous_agent.py** (headless) uses the same servers
- Both share identical tool definitions — no duplication

```
VS Code Copilot Agent Mode  ─────┐
                                  ├── .vscode/mcp.json ──▶ Jira / DD / Splunk / Cribl / Confluence
autonomous_agent.py ─────────────┘
```

You get both interactive (in-editor) AND autonomous (background) from the same config.

---

## File Structure

```
07-autonomous-jira-agent/
├── .vscode/
│   └── mcp.json                  ← VS Code MCP server config (shared with Copilot)
├── .env.example                  ← all required env vars
├── jira_webhook_listener.py      ← FastAPI webhook receiver + asyncio.Queue
├── agent_system_prompt.py        ← detailed investigation instructions
├── autonomous_agent.py           ← main agent (Copilot LLM + 5 MCP servers)
└── DESIGN.md                     ← this file
```

---

## Setup Steps

### 1. Copy env vars
```bash
cp .env.example .env
# Fill in all values
```

### 2. Create GitHub PAT (Copilot LLM access)
```
github.com → Settings → Developer Settings → Personal Access Tokens → Fine-grained
Scopes: copilot (read)
```

### 3. Configure Jira webhook
```
Jira → Project Settings → Webhooks → Add webhook
  URL    : http://<your-machine-ip>:8765/webhook/jira
  Events : Issue Created
```

### 4. Run
```bash
# Single command — starts both webhook listener and agent loop together
uv run autonomous_agent.py
```

### 5. Test it
```bash
# Simulate a Jira webhook locally
curl -X POST http://localhost:8765/webhook/jira \
  -H "Content-Type: application/json" \
  -d '{
    "webhookEvent": "jira:issue_created",
    "issue": {
      "id": "10001",
      "key": "OPS-42",
      "fields": {
        "summary": "Payment service returning 500 errors",
        "description": "Users are reporting checkout failures since 14:30 UTC",
        "priority": {"name": "High"},
        "issuetype": {"name": "Incident"},
        "reporter": {"displayName": "Jane Dev"},
        "project": {"key": "OPS"}
      }
    }
  }'
```

The agent will immediately:
- Read the full ticket from Jira
- Query Datadog for payment service error rate in the last 30 min
- Search Splunk for payment service ERROR logs
- Search Confluence for a payment service runbook
- Post a structured findings comment to OPS-42
- Transition the ticket to Done or Escalate

---

## Extending the Design

| Need | How |
|---|---|
| Multiple projects with different rules | Add `project` routing in `process_ticket()` |
| Slack notification on escalation | Add a Slack MCP server or HTTP tool |
| Human approval before Cribl changes | Use MCP Elicitation (course cheatsheet §Elicitation) |
| Persistent audit log | Write to SQLite (see demo-05 pattern) |
| Rate limiting | Wrap queue consumer with a semaphore |
| Run as a service | Use systemd unit or Docker container |
