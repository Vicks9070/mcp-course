#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "fastapi>=0.111",
#     "uvicorn>=0.29",
#     "pydantic>=2.0",
# ]
# ///

"""
Jira Webhook Listener
=====================
Receives Jira webhook events when tickets are created.
Pushes ticket payloads into an async queue consumed by the autonomous agent.

Jira Setup (one-time):
  Jira → Project Settings → Webhooks → Create webhook
    URL  : http://<your-machine-ip>:8765/webhook/jira
    Events: Issue → Created

Run:
  uv run jira_webhook_listener.py
"""

import asyncio
import logging
from datetime import datetime
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, HTTPException
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

app = FastAPI(title="Jira Webhook Listener")

# Shared queue — the agent loop reads from this
ticket_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()


class JiraWebhookPayload(BaseModel):
    webhookEvent: str
    issue: dict[str, Any]
    user: dict[str, Any] | None = None


@app.post("/webhook/jira")
async def receive_jira_webhook(request: Request):
    """
    Jira posts here on every issue event.
    We filter for 'jira:issue_created' and enqueue the ticket.
    """
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    event = body.get("webhookEvent", "")
    log.info(f"Received Jira event: {event}")

    if event == "jira:issue_created":
        issue = body.get("issue", {})
        ticket = {
            "id": issue.get("id"),
            "key": issue.get("key"),
            "summary": issue.get("fields", {}).get("summary", ""),
            "description": issue.get("fields", {}).get("description", ""),
            "priority": issue.get("fields", {}).get("priority", {}).get("name", "Medium"),
            "issue_type": issue.get("fields", {}).get("issuetype", {}).get("name", ""),
            "reporter": issue.get("fields", {}).get("reporter", {}).get("displayName", ""),
            "project": issue.get("fields", {}).get("project", {}).get("key", ""),
            "created_at": datetime.utcnow().isoformat(),
            "raw": body,
        }
        await ticket_queue.put(ticket)
        log.info(f"Enqueued ticket: {ticket['key']} — {ticket['summary']}")
        return {"status": "queued", "ticket": ticket["key"]}

    # Acknowledge but ignore non-create events
    return {"status": "ignored", "event": event}


@app.get("/health")
def health():
    return {"status": "ok", "queue_depth": ticket_queue.qsize()}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8765, log_level="info")
