"""Dry-run preview: which pages would pass B re-extract for each motor fixture?

For each motor fixture:
  1. Load the cached extraction.
  2. Run pass A (family_backfill.backfill_shared_fields) to take care of
     any patchy nulls.
  3. Identify allowlisted shared fields that are STILL null in any
     family record.
  4. Open the source PDF and run field_recovery.find_recovery_pages to
     pick the targeted pages we'd re-read.
  5. Print per-field hit lists with 1-indexed page numbers + snippets,
     plus the final deduped union of pages that would be sent to Gemini.

No Gemini calls happen here. The point is to confirm — by eye — that the
keyword map picks real spec pages before we spend API money.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Set

from specodex.family_backfill import SHARED_FIELDS_BY_TYPE, backfill_shared_fields
from specodex.field_recovery import FIELD_KEYWORDS, find_recovery_pages
from specodex.merge import merge_per_page_products
from specodex.models.motor import Motor

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_JSON = REPO_ROOT / "tests" / "benchmark" / "fixtures.json"
CACHE_DIR = REPO_ROOT / "tests" / "benchmark" / "cache"
PDF_DIR = REPO_ROOT / "tests" / "benchmark" / "datasheets"


def _load_motors(slug: str) -> List[Motor]:
    cache_path = CACHE_DIR / f"{slug}.json"
    with cache_path.open() as fh:
        payload = json.load(fh)
    products: List[Motor] = []
    for raw in payload.get("extracted", []):
        if raw.get("product_type") != "motor":
            continue
        cleaned = {k: v for k, v in raw.items() if k not in ("PK", "SK")}
        products.append(Motor.model_validate(cleaned))
    return products


def _still_null_fields(products: List[Motor]) -> Set[str]:
    """Allowlisted shared fields that are null on at least one record."""
    null_fields: Set[str] = set()
    for f in SHARED_FIELDS_BY_TYPE["motor"]:
        for p in products:
            if getattr(p, f, None) is None:
                null_fields.add(f)
                break
    # Drop fields we can't really search for textually.
    null_fields.discard("product_family")
    return null_fields


def _preview_one(fixture: dict) -> None:
    slug = fixture["slug"]
    pdf_name = fixture["pdf"]
    pdf_path = PDF_DIR / pdf_name
    if not pdf_path.exists():
        print(f"[{slug}] SKIP — PDF not found at {pdf_path}\n")
        return

    products = _load_motors(slug)
    if not products:
        print(f"[{slug}] SKIP — no motor records in cache\n")
        return

    merged = merge_per_page_products(products)
    backfill_shared_fields(merged)
    null_fields = _still_null_fields(merged)
    if not null_fields:
        print(f"[{slug}] DONE — every allowlisted field already filled after pass A\n")
        return

    print(f"=== {slug} ({len(merged)} variants) ===")
    print(f"  PDF: {pdf_path.name} ({pdf_path.stat().st_size / 1024:.0f} KB)")
    print(f"  Fields still null after pass A: {sorted(null_fields)}")

    pdf_bytes = pdf_path.read_bytes()
    # n_pages for context only
    try:
        import fitz

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        n_pages = len(doc)
        doc.close()
    except Exception:
        n_pages = -1
    print(f"  PDF total pages: {n_pages}")

    fields_to_search = [f for f in null_fields if FIELD_KEYWORDS.get(f)]
    skipped_for_no_keywords = sorted(null_fields - set(fields_to_search))
    if skipped_for_no_keywords:
        print(f"  Skipping (no keywords): {skipped_for_no_keywords}")

    per_field, union = find_recovery_pages(pdf_bytes, fields_to_search)

    if not per_field:
        print("  No keyword hits anywhere in the PDF — pass B would not run.\n")
        return

    for f in sorted(per_field):
        hits = per_field[f]
        print(f"\n  -- field: {f} --")
        for h in hits:
            print(f"    p{h.page_display:3d}  match='{h.matched_keyword}'")
            print(f"          …{h.snippet}…")

    print(
        f"\n  Pages that would be re-extracted (deduped union, cap 10): "
        f"{sorted(p + 1 for p in union)}"
    )
    print(
        f"  Cost ratio: re-reads {len(union)}/{n_pages} pages "
        f"({len(union) / max(n_pages, 1):.1%} of catalog)\n"
    )


def main() -> None:
    with FIXTURES_JSON.open() as fh:
        fixtures = json.load(fh)
    motor_fixtures = [f for f in fixtures if f["product_type"] == "motor"]
    print(
        f"Previewing pass-B page selection for {len(motor_fixtures)} motor fixtures\n"
    )
    for fix in motor_fixtures:
        _preview_one(fix)


if __name__ == "__main__":
    main()
