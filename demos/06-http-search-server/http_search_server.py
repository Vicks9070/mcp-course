#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "mcp[cli]==1.9.3",
#     "httpx>=0.27",
# ]
# ///

"""
OReilly MCP Server - HTTP & Search Tools
=========================================
Tools:
  - fetch_url         : Fetch raw HTML/text from any URL
  - fetch_url_clean   : Fetch a URL and return readable plain text (strips HTML)
  - web_search        : Search the web via DuckDuckGo and return top results
  - search_and_fetch  : Search the web and fetch the top result's content

Resources:
  - search://history  : Log of all tool calls made this session

Run:     uv run ./http_search_server.py
Inspect: mcp dev ./http_search_server.py
"""

import json
import logging
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlencode, quote_plus

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("oreilly-http-search")

_HEADERS = {"User-Agent": "Mozilla/5.0 (OReilly-MCP/1.0; +https://oreilly.com)"}
_session_log: list[str] = []


def _log(msg: str):
    _session_log.append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")


# ---------------------------------------------------------------------------
# HTML → plain-text using stdlib only
# ---------------------------------------------------------------------------
class _TextExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "nav", "footer", "header", "noscript", "svg"}

    def __init__(self):
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            text = data.strip()
            if text:
                self.parts.append(text)


def _html_to_text(html: str) -> str:
    p = _TextExtractor()
    p.feed(html)
    return "\n".join(p.parts)


# ---------------------------------------------------------------------------
# Tool 1: fetch_url
# ---------------------------------------------------------------------------
@mcp.tool()
def fetch_url(url: str, timeout: int = 15) -> str:
    """Fetch the raw content (HTML or plain text) from a given URL.

    Args:
        url: The full URL to fetch (must start with http:// or https://).
        timeout: Request timeout in seconds (default 15).

    Returns:
        The response body as a string (up to 20 000 chars).
    """
    _log(f"fetch_url: {url}")
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        response = client.get(url, headers=_HEADERS)
        response.raise_for_status()
        return response.text[:20_000]


# ---------------------------------------------------------------------------
# Tool 2: fetch_url_clean
# ---------------------------------------------------------------------------
@mcp.tool()
def fetch_url_clean(url: str, timeout: int = 15) -> str:
    """Fetch a URL and return only the human-readable text (HTML tags removed).

    Args:
        url: The full URL to fetch.
        timeout: Request timeout in seconds (default 15).

    Returns:
        Plain text extracted from the page (up to 10 000 chars).
    """
    _log(f"fetch_url_clean: {url}")
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        response = client.get(url, headers=_HEADERS)
        response.raise_for_status()
        text = _html_to_text(response.text)
        # Collapse excess blank lines
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text[:10_000]


# ---------------------------------------------------------------------------
# Tool 3: web_search  (DuckDuckGo Instant Answer JSON API - no key needed)
# ---------------------------------------------------------------------------
@mcp.tool()
def web_search(query: str, max_results: int = 5) -> str:
    """Search the web using DuckDuckGo and return top results.

    Uses the DuckDuckGo Instant Answer API (no API key required).

    Args:
        query: The search query string.
        max_results: Number of results to return (1-10, default 5).

    Returns:
        Formatted list of results with title, URL, and snippet.
    """
    _log(f"web_search: '{query}' (max={max_results})")
    max_results = max(1, min(max_results, 10))

    params = urlencode({
        "q": query,
        "format": "json",
        "no_html": "1",
        "skip_disambig": "1",
    })
    url = f"https://api.duckduckgo.com/?{params}"

    with httpx.Client(follow_redirects=True, timeout=15) as client:
        resp = client.get(url, headers=_HEADERS)
        resp.raise_for_status()
        data = resp.json()

    results = []

    # Instant answer / abstract
    if data.get("AbstractText") and data.get("AbstractURL"):
        results.append(
            f"[Instant Answer]\n"
            f"Title  : {data.get('Heading', 'N/A')}\n"
            f"URL    : {data['AbstractURL']}\n"
            f"Summary: {data['AbstractText'][:500]}"
        )

    # Related topics
    for topic in data.get("RelatedTopics", [])[:max_results]:
        if isinstance(topic, dict) and topic.get("FirstURL"):
            text = topic.get("Text", "")
            results.append(
                f"Title  : {text[:80]}\n"
                f"URL    : {topic['FirstURL']}"
            )

    if not results:
        return f"No DuckDuckGo instant results for '{query}'. Try fetch_url_clean with a direct URL."

    return "\n---\n".join(results[:max_results])


# ---------------------------------------------------------------------------
# Tool 4: search_and_fetch
# ---------------------------------------------------------------------------
@mcp.tool()
def search_and_fetch(query: str) -> str:
    """Search DuckDuckGo and return the clean text content of the top result page.

    Args:
        query: The search query string.

    Returns:
        Plain text content of the top result page (up to 10 000 chars).
    """
    _log(f"search_and_fetch: '{query}'")

    params = urlencode({
        "q": query,
        "format": "json",
        "no_html": "1",
        "skip_disambig": "1",
    })
    url = f"https://api.duckduckgo.com/?{params}"

    with httpx.Client(follow_redirects=True, timeout=15) as client:
        resp = client.get(url, headers=_HEADERS)
        resp.raise_for_status()
        data = resp.json()

    # Prefer the abstract URL, then first related topic URL
    top_url = data.get("AbstractURL", "")
    if not top_url:
        for topic in data.get("RelatedTopics", []):
            if isinstance(topic, dict) and topic.get("FirstURL"):
                top_url = topic["FirstURL"]
                break

    if not top_url:
        return f"Could not find a URL for '{query}'. Try fetch_url_clean with a direct URL."

    _log(f"  -> fetching: {top_url}")
    return fetch_url_clean(top_url)


# ---------------------------------------------------------------------------
# Resource: search://history
# ---------------------------------------------------------------------------
@mcp.resource("search://history")
def get_search_history() -> str:
    """Returns the activity log of all tool calls made during this session."""
    if not _session_log:
        return "No activity yet this session."
    return "\n".join(_session_log)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.info("OReilly HTTP & Search MCP server starting (stdio)...")
    mcp.run(transport="stdio")
