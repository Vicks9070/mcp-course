#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "openai-agents>=0.0.14",
#     "mcp>=1.9.3",
#     "openai>=1.30",
#     "fastapi>=0.111",
#     "uvicorn>=0.29",
#     "python-dotenv>=1.0",
# ]
# ///

"""
Autonomous Jira Triage Agent
=============================
Based on OReilly MCP course patterns (demo-05 OpenAI Agents + MCPServerStdio).

Key design:
  - Uses GitHub Copilot as the LLM (free for Copilot subscribers, OpenAI-compatible)
  - Connects to 5 MCP servers: Jira, Confluence, Datadog, Splunk, Cribl
  - Polls the webhook listener's ticket queue and processes tickets autonomously

Run:
  # Terminal 1 — start the webhook listener
  uv run jira_webhook_listener.py

  # Terminal 2 — start the agent loop
  uv run autonomous_agent.py

Environment variables needed (set in .env):
  GITHUB_TOKEN         — GitHub PAT with `copilot` scope (free LLM access)
  JIRA_HOST / JIRA_EMAIL / JIRA_API_TOKEN
  CONFLUENCE_HOST / CONFLUENCE_EMAIL / CONFLUENCE_API_TOKEN
  DD_API_KEY / DD_APP_KEY / DD_SITE
  SPLUNK_HOST / SPLUNK_TOKEN
  CRIBL_URL / CRIBL_TOKEN
"""

import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI
from agents import Agent, Runner, set_default_openai_client, set_default_openai_api
from agents.mcp import MCPServerStdio

from agent_system_prompt import SYSTEM_PROMPT
from jira_webhook_listener import ticket_queue

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. Point OpenAI Agents SDK at GitHub Copilot's API (free, no billing)
#    Copilot exposes an OpenAI-compatible endpoint authenticated with a
#    GitHub Personal Access Token that has the `copilot` scope.
# ---------------------------------------------------------------------------
copilot_client = AsyncOpenAI(
    base_url="https://api.githubcopilot.com",
    api_key=os.environ["GITHUB_TOKEN"],
)
set_default_openai_client(copilot_client)
set_default_openai_api("chat_completions")   # use /chat/completions endpoint

COPILOT_MODEL = "gpt-4o"   # or "claude-3.5-sonnet" if your Copilot plan includes it


# ---------------------------------------------------------------------------
# 2. MCP server definitions — mirror of .vscode/mcp.json
#    Each server runs as a local subprocess (stdio transport).
#    These are the SAME servers VS Code Copilot Agent Mode uses.
# ---------------------------------------------------------------------------
def _env(*keys: str) -> dict[str, str]:
    """Pull env vars by name, skip missing ones."""
    return {k: os.environ[k] for k in keys if k in os.environ}


MCP_SERVER_CONFIGS = {
    "jira": MCPServerStdio(
        name="jira",
        params={
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-jira"],
            "env": _env("JIRA_HOST", "JIRA_EMAIL", "JIRA_API_TOKEN"),
        },
        cache_tools_list=True,
    ),
    "confluence": MCPServerStdio(
        name="confluence",
        params={
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-confluence"],
            "env": _env("CONFLUENCE_HOST", "CONFLUENCE_EMAIL", "CONFLUENCE_API_TOKEN"),
        },
        cache_tools_list=True,
    ),
    "datadog": MCPServerStdio(
        name="datadog",
        params={
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-datadog"],
            "env": _env("DD_API_KEY", "DD_APP_KEY", "DD_SITE"),
        },
        cache_tools_list=True,
    ),
    "splunk": MCPServerStdio(
        name="splunk",
        params={
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-splunk"],
            "env": _env("SPLUNK_HOST", "SPLUNK_TOKEN"),
        },
        cache_tools_list=True,
    ),
    "cribl": MCPServerStdio(
        name="cribl",
        params={
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-cribl"],
            "env": _env("CRIBL_URL", "CRIBL_TOKEN"),
        },
        cache_tools_list=True,
    ),
}


# ---------------------------------------------------------------------------
# 3. Build the Agent
#    Follows demo-05 pattern: Agent(..., mcp_servers=[...])
# ---------------------------------------------------------------------------
async def build_agent(servers: list[MCPServerStdio]) -> Agent:
    for server in servers:
        await server.connect()
        log.info(f"Connected to MCP server: {server.name}")

    return Agent(
        name="Autonomous Jira Triage Agent",
        model=COPILOT_MODEL,
        instructions=SYSTEM_PROMPT,
        mcp_servers=servers,
    )


# ---------------------------------------------------------------------------
# 4. Process a single ticket
# ---------------------------------------------------------------------------
async def process_ticket(ticket: dict, agent: Agent) -> None:
    ticket_key = ticket["key"]
    summary = ticket["summary"]
    log.info(f"Processing ticket: {ticket_key} — {summary}")

    prompt = (
        f"A new Jira ticket has been created. Investigate and resolve it autonomously.\n\n"
        f"Ticket Key : {ticket_key}\n"
        f"Summary    : {summary}\n"
        f"Description: {ticket.get('description', 'No description provided')}\n"
        f"Priority   : {ticket.get('priority', 'Medium')}\n"
        f"Type       : {ticket.get('issue_type', 'Unknown')}\n"
        f"Reporter   : {ticket.get('reporter', 'Unknown')}\n"
        f"Project    : {ticket.get('project', 'Unknown')}\n"
        f"Created    : {ticket.get('created_at', datetime.utcnow().isoformat())}\n\n"
        f"Follow the investigation workflow in your instructions exactly."
    )

    try:
        result = await Runner.run(starting_agent=agent, input=prompt)
        log.info(f"Ticket {ticket_key} processed. Agent output:\n{result.final_output}")
    except Exception as e:
        log.error(f"Agent failed on ticket {ticket_key}: {e}", exc_info=True)


# ---------------------------------------------------------------------------
# 5. Main loop — poll queue and dispatch
# ---------------------------------------------------------------------------
async def agent_loop():
    log.info("Starting Autonomous Jira Triage Agent...")
    log.info(f"Using LLM  : GitHub Copilot ({COPILOT_MODEL}) — no extra billing")
    log.info(f"MCP Servers: {list(MCP_SERVER_CONFIGS.keys())}")
    log.info("Waiting for Jira tickets via webhook queue...")

    servers = list(MCP_SERVER_CONFIGS.values())
    agent = await build_agent(servers)

    while True:
        try:
            # Block until a ticket arrives (timeout allows graceful shutdown)
            ticket = await asyncio.wait_for(ticket_queue.get(), timeout=5.0)
            asyncio.create_task(process_ticket(ticket, agent))
        except asyncio.TimeoutError:
            pass  # No ticket yet — keep waiting
        except asyncio.CancelledError:
            break

    # Cleanup
    for server in servers:
        try:
            await server.cleanup()
        except Exception:
            pass
    log.info("Agent loop stopped.")


# ---------------------------------------------------------------------------
# 6. Entry point — run webhook listener + agent loop together
# ---------------------------------------------------------------------------
async def main():
    import uvicorn
    from jira_webhook_listener import app as webhook_app

    config = uvicorn.Config(webhook_app, host="0.0.0.0", port=8765, log_level="warning")
    server = uvicorn.Server(config)

    await asyncio.gather(
        server.serve(),   # webhook listener
        agent_loop(),     # agent consumer
    )


if __name__ == "__main__":
    asyncio.run(main())
