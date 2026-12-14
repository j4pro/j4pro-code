"""Web tools: search and fetch, sized to keep token use low."""

from __future__ import annotations

import asyncio
import os
import re
from typing import Any

import httpx
from langchain_core.tools import BaseTool, tool
from markdownify import markdownify

USER_AGENT = "Mozilla/5.0 (compatible; j4pro-code/0.1)"


async def _tavily(query: str, max_results: int) -> list[dict[str, str]]:
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            "https://api.tavily.com/search",
            json={"query": query, "max_results": max_results, "search_depth": "basic"},
            headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}"},
        )
        resp.raise_for_status()
        data = resp.json()
    return [
        {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
        for r in data.get("results", [])
    ]


async def _ddg(query: str, max_results: int) -> list[dict[str, str]]:
    from ddgs import DDGS

    def run() -> list[dict[str, Any]]:
        return DDGS().text(query, max_results=max_results * 2)

    results = await asyncio.to_thread(run)
    cleaned = [
        {"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
        for r in results
        if str(r.get("href", "")).startswith(("http://", "https://"))  # drop engine redirect links
    ]
    return cleaned[:max_results]


def _clean_markdown(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def make_web_tools(provider: str = "auto", max_fetch_chars: int = 20_000) -> list[BaseTool]:
    @tool
    async def web_search(query: str, max_results: int = 5) -> str:
        """Search the web. Returns titles, URLs and short snippets.

        Use web_fetch afterwards to read a specific page.
        """
        max_results = max(1, min(max_results, 10))
        use_tavily = provider == "tavily" or (provider == "auto" and os.environ.get("TAVILY_API_KEY"))
        try:
            results = await (_tavily if use_tavily else _ddg)(query, max_results)
        except Exception as exc:  # noqa: BLE001
            return f"Search failed: {exc}"
        if not results:
            return "No results."
        lines = []
        for i, r in enumerate(results, 1):
            snippet = " ".join(r["snippet"].split())[:300]
            lines.append(f"{i}. {r['title']}\n   {r['url']}\n   {snippet}")
        return "\n".join(lines)

    @tool
    async def web_fetch(url: str, offset: int = 0, max_chars: int = 0) -> str:
        """Fetch a URL and return its content as markdown.

        Long pages are returned in chunks: pass `offset` (character offset) to read
        further. `max_chars` limits the chunk size (default is the configured limit).
        """
        limit = max_chars if 0 < max_chars <= max_fetch_chars * 2 else max_fetch_chars
        try:
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT}
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as exc:
            return f"Fetch failed: {exc}"
        if resp.status_code >= 400:
            return f"Fetch failed: HTTP {resp.status_code}"
        ctype = resp.headers.get("content-type", "")
        if "html" in ctype:
            html = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer)[^>]*>.*?</\1>", "", resp.text)
            text = _clean_markdown(markdownify(html, heading_style="ATX"))
        elif ctype.startswith("text/") or "json" in ctype or "xml" in ctype:
            text = resp.text
        else:
            return f"Unsupported content type: {ctype or 'unknown'} ({len(resp.content)} bytes)"
        total = len(text)
        chunk = text[offset : offset + limit]
        header = f"[{url} | chars {offset}-{offset + len(chunk)} of {total}]\n"
        footer = (
            f"\n\n[truncated: call web_fetch with offset={offset + len(chunk)} to continue]"
            if offset + len(chunk) < total
            else ""
        )
        return header + chunk + footer

    return [web_search, web_fetch]
