"""Targeted page selection for shared-field recovery (pass B preview).

Pass A (``family_backfill``) propagates fields across siblings when the
first-pass extraction got the field for *some* variants in a family.
That fails entirely when the field is uniformly missing — usually
because the spec lives on an intro / certification / environmental page
that ``page_finder`` ranked too low to send to Gemini.

Pass B's design constraint (from Nick):

    "ONLY look again at pages that have a text match against the
    schema. This is not a deep, wide search but rather a target,
    specific confident second look at areas where there's high
    confidence of data."

So: for each field we want to recover, this module finds the small set
of PDF pages whose text contains literal keyword hits for that field.
No fuzzy matching, no embeddings, no LLM calls — just substring search
gated by per-field keyword lists curated to match what vendors actually
print.

This module does the *selection*. The Gemini round-trip is a separate
follow-up; ship that only once the dry-run page picks look right.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)


# Per-field keywords. Each list is OR-matched against lowercased page
# text. Lists are intentionally short and high-precision: catalog
# vendors print these terms verbatim when they list the spec, so a hit
# is a strong signal. Anything that would match marketing copy or a
# table of contents has been left out.
FIELD_KEYWORDS: Mapping[str, Tuple[str, ...]] = {
    "ip_rating": (
        "ip rating",
        "ip54",
        "ip55",
        "ip65",
        "ip66",
        "ip67",
        "ip68",
        "ingress protection",
        "degree of protection",
        "protection class",
        "protection rating",
    ),
    "warranty": (
        "warranty",
        "warranty period",
        "limited warranty",
        "guarantee period",
    ),
    "frame_size": (
        "frame size",
        "frame number",
        "frame designation",
        "nema 17",
        "nema 23",
        "nema 34",
        "nema 42",
        "iec 80",
        "iec 90",
        "iec 100",
        "flange size",
    ),
    "motor_mount_pattern": (
        "mounting pattern",
        "mount pattern",
        "bolt circle",
        "pcd",
        "flange dimensions",
        "mounting dimensions",
        "nema flange",
        "iec flange",
    ),
    "encoder_feedback_support": (
        "encoder",
        "resolver",
        "feedback device",
        "feedback option",
        "absolute encoder",
        "incremental encoder",
        "single-turn",
        "multi-turn",
    ),
    "type": (
        "motor type",
        "brushless dc",
        "brushed dc",
        "ac servo",
        "permanent magnet",
        "synchronous motor",
        "induction motor",
    ),
    "series": (
        "series overview",
        "product series",
        "series description",
        "series features",
    ),
    "release_year": (
        # release_year almost never appears as searchable text — usually
        # implied by document metadata or a footer like "© 2024 Nidec".
        # Listed here so the field name is recognized, but the dry-run
        # will report low hit counts and we should skip recovery for it.
        "© 20",
        "copyright 20",
        "release date",
    ),
    "product_family":
    # product_family is the grouping key — every record should already
    # have it after pass A. Provided here for completeness; the dry-run
    # would just rediscover what's already known.
    (),
}


@dataclass(frozen=True)
class PageHit:
    """One page that matched at least one keyword for one field."""

    page_index: int  # 0-indexed PDF page
    field: str
    matched_keyword: str
    snippet: str  # ~120 chars around the match, for human review

    @property
    def page_display(self) -> int:
        """1-indexed page number for human-facing output."""
        return self.page_index + 1


def _extract_snippet(text: str, keyword: str, window: int = 60) -> str:
    """Return a ~(2*window)-char excerpt around the first keyword hit."""
    idx = text.find(keyword)
    if idx < 0:
        return ""
    start = max(0, idx - window)
    end = min(len(text), idx + len(keyword) + window)
    snippet = text[start:end]
    snippet = " ".join(snippet.split())  # collapse newlines / whitespace
    return snippet


def find_recovery_pages(
    pdf_bytes: bytes,
    fields: Iterable[str],
    *,
    keywords: Optional[Mapping[str, Tuple[str, ...]]] = None,
    max_pages_per_field: int = 3,
    max_total_pages: int = 10,
) -> Tuple[Dict[str, List[PageHit]], FrozenSet[int]]:
    """Find pages worth re-reading for the given missing fields.

    Args:
        pdf_bytes: Raw PDF bytes.
        fields: Field names whose values we want to recover. Only fields
            present in ``keywords`` (or the module default) are searched.
        keywords: Per-field keyword override. ``None`` uses
            ``FIELD_KEYWORDS``.
        max_pages_per_field: Cap hits per field — take the earliest
            matching pages and stop. Most catalogs print a shared spec
            once or twice; a third hit rarely adds info.
        max_total_pages: Cap the union across fields. Pages selected
            beyond this are dropped (lowest-priority fields first).

    Returns:
        ``(per_field_hits, page_union)``. ``per_field_hits`` maps each
        searched field to its list of ``PageHit`` (page-ordered).
        ``page_union`` is the deduplicated 0-indexed page set that
        would be sent to the LLM for re-extraction.
    """
    kw_map = keywords or FIELD_KEYWORDS
    try:
        import fitz
    except ImportError:
        logger.warning("PyMuPDF not installed; field recovery requires it")
        return {}, frozenset()

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    n_pages = len(doc)

    # Pre-extract lowercased per-page text once. PDFs can be hundreds of
    # pages, so doing this for each field separately would be wasteful.
    page_texts: List[str] = []
    for i in range(n_pages):
        page_texts.append(doc[i].get_text().lower())
    doc.close()

    per_field: Dict[str, List[PageHit]] = {}
    for f in fields:
        kws = kw_map.get(f)
        if not kws:
            continue
        hits: List[PageHit] = []
        seen_pages: set[int] = set()
        for page_idx, text in enumerate(page_texts):
            if not text:
                continue
            for kw in kws:
                if kw in text:
                    if page_idx in seen_pages:
                        break  # one hit per page per field is enough
                    snippet = _extract_snippet(text, kw)
                    hits.append(
                        PageHit(
                            page_index=page_idx,
                            field=f,
                            matched_keyword=kw,
                            snippet=snippet,
                        )
                    )
                    seen_pages.add(page_idx)
                    break  # don't double-count same page for same field
            if len(hits) >= max_pages_per_field:
                break
        if hits:
            per_field[f] = hits

    # Build the deduped page union, fields with FEWER hits get priority
    # (they're the most-constrained signal — losing one of their few
    # pages hurts more than losing one of a high-hit field's many).
    ordered_fields = sorted(per_field, key=lambda f: len(per_field[f]))
    page_union: List[int] = []
    seen: set[int] = set()
    for f in ordered_fields:
        for h in per_field[f]:
            if h.page_index in seen:
                continue
            if len(page_union) >= max_total_pages:
                break
            page_union.append(h.page_index)
            seen.add(h.page_index)
        if len(page_union) >= max_total_pages:
            break

    return per_field, frozenset(page_union)


__all__ = [
    "FIELD_KEYWORDS",
    "PageHit",
    "find_recovery_pages",
]
