"""Web search providers (pilot part C1): adapters for search services an admin configures
(SearXNG, Serper, Jina, You.com, Firecrawl, or a custom endpoint), plus quota counting and a
circuit breaker. Live answering (part C2) uses `service.search` and a provider's fetcher.

Named `websearch` because `lumen/web/` holds the packaged portal files.
"""
