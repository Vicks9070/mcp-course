#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = ["mcp[cli]==1.9.3"]
# ///

"""
Test client for the OReilly HTTP & Search MCP server.

Usage:
    uv run test_client.py                        # list tools only
    uv run test_client.py search                 # run a web_search demo
    uv run test_client.py fetch <url>            # run fetch_url_clean on a URL
    uv run test_client.py copilot               # search for GitHub Copilot CLI
"""

import asyncio
import sys
from contextlib import AsyncExitStack
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = "./http_search_server.py"


async def run(mode: str = "list", extra: str = ""):
    params = StdioServerParameters(command="uv", args=["run", SERVER], env=None)

    async with AsyncExitStack() as stack:
        transport = await stack.enter_async_context(stdio_client(params))
        stdio, write = transport
        session = await stack.enter_async_context(ClientSession(stdio, write))
        await session.initialize()

        tools = (await session.list_tools()).tools
        resources = (await session.list_resources()).resources

        print("=" * 60)
        print("  OReilly HTTP & Search MCP Server - Connected!")
        print("=" * 60)
        print(f"\nTools ({len(tools)}):")
        for t in tools:
            desc = (t.description or "").split("\n")[0]
            print(f"  {t.name:<22} {desc}")
        print(f"\nResources ({len(resources)}):")
        for r in resources:
            print(f"  {r.uri}")

        if mode == "search":
            query = extra or "GitHub Copilot CLI features and commands"
            print(f"\n[web_search] query: '{query}'")
            print("-" * 60)
            result = await session.call_tool("web_search", {"query": query, "max_results": 5})
            print(result.content[0].text)

        elif mode == "fetch":
            url = extra or "https://cli.github.com"
            print(f"\n[fetch_url_clean] url: {url}")
            print("-" * 60)
            result = await session.call_tool("fetch_url_clean", {"url": url})
            print(result.content[0].text[:3000])

        elif mode == "copilot":
            print("\n[search_and_fetch] query: 'GitHub Copilot CLI'")
            print("-" * 60)
            result = await session.call_tool("search_and_fetch", {"query": "GitHub Copilot CLI"})
            print(result.content[0].text[:3000])

            print("\n[search://history resource]")
            print("-" * 60)
            hist = await session.read_resource("search://history")
            print(hist.contents[0].text)

        print("\nDone.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "list"
    extra = sys.argv[2] if len(sys.argv) > 2 else ""
    asyncio.run(run(mode, extra))
