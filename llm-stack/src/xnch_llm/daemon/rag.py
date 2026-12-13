from typing import Any, Protocol, cast

import httpx


class RagClient(Protocol):
    def search(
        self,
        query: str,
        k: int = 8,
        path_prefix: str | None = None,
        doc_type: str | None = None,
    ) -> list[dict[str, Any]]: ...


class HttpRagClient:
    """Thin client for the ragd service (`POST /search`)."""

    def __init__(self, base_url: str = "http://127.0.0.1:8000", timeout: float = 30.0) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout

    def search(
        self,
        query: str,
        k: int = 8,
        path_prefix: str | None = None,
        doc_type: str | None = None,
    ) -> list[dict[str, Any]]:
        resp = httpx.post(
            f"{self._base}/search",
            json={"query": query, "k": k, "path_prefix": path_prefix, "doc_type": doc_type},
            timeout=self._timeout,
        )
        resp.raise_for_status()
        return cast(list[dict[str, Any]], resp.json())


class FakeRagClient:
    """Test double: returns canned chunks or raises a canned error."""

    def __init__(
        self,
        results: list[dict[str, Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.results = results or []
        self.error = error
        self.queries: list[str] = []

    def search(
        self,
        query: str,
        k: int = 8,
        path_prefix: str | None = None,
        doc_type: str | None = None,
    ) -> list[dict[str, Any]]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.results[:k]


def assemble_rag_messages(
    messages: list[dict[str, str]],
    chunks: list[dict[str, Any]],
    max_chars: int = 6000,
) -> list[dict[str, str]]:
    """Prepend retrieved chunks as a system message; truncate to max_chars total."""
    if not chunks:
        return messages
    budget = max_chars
    parts: list[str] = []
    for index, chunk in enumerate(chunks, start=1):
        source = chunk.get("path") or chunk.get("source_path") or chunk.get("source") or "unknown"
        text = str(chunk.get("content") or chunk.get("text") or "")
        entry = f"[{index}] source: {source}\n{text}"
        if len(entry) > budget:
            entry = entry[:budget]
        budget -= len(entry)
        parts.append(entry)
        if budget <= 0:
            break
    context = "Retrieved context (cite sources when relevant):\n\n" + "\n\n".join(parts)
    return [{"role": "system", "content": context}, *messages]
