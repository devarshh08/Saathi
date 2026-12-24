"""The retrieval-augmented generation pipeline for one chat turn.

Query building, retrieval and augmentation in sequence: the person's message is turned into a
search query using the conversation so far, the hybrid retriever finds cards and passages above
their thresholds, and those become a hidden reference note plus the sources shown in the
interface. Retrieval never blocks a reply: on any failure the turn simply goes ahead without it.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from typing import Any

from .augment import reference_note, sources_for
from .query import build_query
from .retriever import HybridRetriever, Hits


class RAGPipeline:
    """Builds the query, retrieves and augments. ``retriever`` is None until an index is loaded."""

    def __init__(self, retriever: HybridRetriever | None = None) -> None:
        self.retriever = retriever

    async def hits(self, query: str) -> Hits:
        """Cards and passages for a query (none without an index)."""
        if self.retriever is None:
            return {'cards': [], 'passages': []}
        return await self.retriever.retrieve(query)

    async def retrieve(
        self, message: str, history: Sequence[Mapping[str, str]]
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """(reference note for the model or None, sources to show) for this turn.

        Messages under four words are not searched. If building the note fails, the sources
        (already worked out) are still returned.
        """
        query = build_query(message, history)
        if query is None:
            return None, []
        try:
            hits = await self.hits(query)
            sources = sources_for(hits)
        except Exception as err:
            print('Knowledge search failed:', err, file=sys.stderr)
            return None, []
        try:
            return reference_note(hits), sources
        except Exception as err:
            print('Knowledge search failed:', err, file=sys.stderr)
            return None, sources
