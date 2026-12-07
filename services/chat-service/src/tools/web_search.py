import hashlib

import httpx

from config.settings import SettingsManager
from src.domain.knowledge.provenance import (
    default_provenance_tracker,
    generate_uuid7,
)
from src.domain.knowledge.source import Source
from src.features.rag.chat.shared.agent_runtime.events import ProgressReporter

settings = SettingsManager.get_instance().get_settings()


class WebSearchTool:
    def __init__(
        self,
        searxng_url: str = settings.SEARXNG_URL,
        top_pages: int = settings.WEB_SEARCH_TOP_PAGES,
        user: str | None = None,
    ) -> None:
        """Configure the SearXNG endpoint, result limit, and provenance owner."""
        self.searxng_url = searxng_url
        self.top_pages = top_pages
        self.user = user

    async def search(self, query: str, reporter: ProgressReporter) -> list[Source]:
        """Search SearXNG and return bounded, deduplicated web sources."""
        progress_id = reporter.start(
            "web_search", "Web research", f"Searching the web for: {query}"
        )
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"{self.searxng_url.rstrip('/')}/search",
                    params={"q": query, "format": "json"},
                )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(
                payload.get("results"), list
            ):
                raise ValueError(  # noqa: TRY004
                    "SearXNG returned an invalid search response."
                )

            sources: list[Source] = []
            seen_urls = set()
            for item in payload["results"]:
                if not isinstance(item, dict):
                    continue
                clean_url = str(item.get("url") or "").strip().rstrip(".,;:")
                if (
                    not clean_url.startswith(("http://", "https://"))
                    or clean_url in seen_urls
                ):
                    continue
                seen_urls.add(clean_url)
                title = str(item.get("title") or clean_url).strip()
                source_id = generate_uuid7()
                default_provenance_tracker.register(
                    "web",
                    knowledge_source_id=source_id,
                    filename=title,
                    origin_uri=clean_url,
                    uploaded_by=self.user,
                )
                default_provenance_tracker.advance_stage(source_id, "retrieved")
                sources.append(
                    Source(
                        type="web",
                        knowledge_source_id=source_id,
                        source_kind="web",
                        filename=title,
                        chunk_number=1,
                        uri=clean_url,
                        text=str(item.get("content") or "").strip()[:8000],
                        id=hashlib.sha256(clean_url.encode("utf-8")).hexdigest(),
                    )
                )
                if len(sources) >= self.top_pages:
                    break
            reporter.complete(
                progress_id,
                "web_search",
                "Web research",
                f"Retrieved {len(sources)} web source(s)",
            )
            return sources
        except Exception:
            reporter.error(
                progress_id, "web_search", "Web research", "Web search failed"
            )
            raise
