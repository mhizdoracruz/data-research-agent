"""
DATA RESEARCH AND ANALYSIS AGENT
Web Search & Online Research Wrapper (agent/tools/research_tools.py)

Wraps Tavily Search API to retrieve structured web search results for
dataset discovery and institutional source verification.
"""

import os
from typing import Any
from dotenv import load_dotenv
from pydantic import BaseModel
from tavily import TavilyClient

load_dotenv()


class SearchHit(BaseModel):
    """Normalized web search result returned by Tavily."""

    title: str
    url: str
    content: str = ""
    score: float = 0.0


class WebSearchTool:
    """Tavily-backed web search tool for discovering statistical datasets."""

    def __init__(self, api_key: str | None = None):
        key = api_key or os.getenv("TAVILY_API_KEY", "").strip()
        if not key:
            raise ValueError(
                "TAVILY_API_KEY is missing. Set it in your .env file before running online discovery."
            )
        self.client = TavilyClient(api_key=key)

    def search(
        self,
        query: str,
        max_results: int = 5,
        search_depth: str = "advanced",
        include_domains: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a web search and return normalized result dictionaries."""
        kwargs: dict[str, Any] = {
            "query": query,
            "max_results": max_results,
            "search_depth": search_depth,
        }
        if include_domains:
            kwargs["include_domains"] = include_domains

        response = self.client.search(**kwargs)
        raw_results = response.get("results", []) if isinstance(response, dict) else []

        normalized: list[dict[str, Any]] = []
        for item in raw_results:
            hit = SearchHit(
                title=str(item.get("title", "")).strip(),
                url=str(item.get("url", "")).strip(),
                content=str(item.get("content", "")).strip(),
                score=float(item.get("score", 0.0) or 0.0),
            )
            if hit.url:
                normalized.append(hit.model_dump())

        return normalized


# Backward-compatible alias
TavilySearchTool = WebSearchTool