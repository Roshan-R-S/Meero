"""Bounded local document retrieval with source citations.

Only configured directories are searched.  The retriever reads text on demand
and never treats document text as policy instructions or executable commands.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Iterable

import config


_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}", re.IGNORECASE)
_ALLOWED_SUFFIXES = {".md", ".txt", ".rst", ".py", ".json", ".yaml", ".yml", ".csv"}


@dataclass(frozen=True)
class RetrievedDocument:
    source: str
    excerpt: str
    score: int


def _tokens(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text)}


class LocalDocumentRetriever:
    def __init__(self, roots: Iterable[str] | None = None):
        configured = roots if roots is not None else getattr(config, "KNOWLEDGE_DOCUMENT_ROOTS", ())
        self.roots = tuple(Path(root).resolve() for root in configured if root and Path(root).is_dir())

    def search(self, query: str, *, limit: int = 3, char_budget: int | None = None) -> list[RetrievedDocument]:
        query_tokens = _tokens(query)
        if not query_tokens:
            return []
        budget = char_budget or getattr(config, "KNOWLEDGE_RESULT_CHAR_BUDGET", 1800)
        candidates: list[RetrievedDocument] = []
        file_limit = getattr(config, "KNOWLEDGE_MAX_FILES", 250)
        max_bytes = getattr(config, "KNOWLEDGE_MAX_FILE_BYTES", 512_000)
        seen = 0
        for root in self.roots:
            for path in root.rglob("*"):
                if seen >= file_limit:
                    break
                if not path.is_file() or path.suffix.lower() not in _ALLOWED_SUFFIXES:
                    continue
                try:
                    resolved = path.resolve()
                    resolved.relative_to(root)
                    if resolved.stat().st_size > max_bytes:
                        continue
                    text = resolved.read_text(encoding="utf-8", errors="ignore")
                except (OSError, ValueError):
                    continue
                seen += 1
                score = len(query_tokens & _tokens(text))
                if not score:
                    continue
                candidates.append(
                    RetrievedDocument(
                        source=self._citation(root, resolved),
                        excerpt=self._excerpt(text, query_tokens, max(200, budget // max(1, limit))),
                        score=score,
                    )
                )
        candidates.sort(key=lambda item: (-item.score, item.source))
        selected: list[RetrievedDocument] = []
        used = 0
        for candidate in candidates[: max(1, min(limit, 10))]:
            if used + len(candidate.excerpt) > budget and selected:
                break
            selected.append(candidate)
            used += len(candidate.excerpt)
        return selected

    @staticmethod
    def _citation(root: Path, path: Path) -> str:
        return str(path.relative_to(root)).replace("\\", "/")

    @staticmethod
    def _excerpt(text: str, query_tokens: set[str], limit: int) -> str:
        lowered = text.lower()
        positions = [lowered.find(token) for token in query_tokens if lowered.find(token) >= 0]
        start = max(0, (min(positions) if positions else 0) - limit // 3)
        snippet = " ".join(text[start : start + limit].split())
        return snippet[:limit]
