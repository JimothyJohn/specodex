"""Quick benchmark: how many nulls does family-backfill recover on motors?

Loads the cached extraction responses for each motor fixture (no Gemini
calls, no money spent), runs ``backfill_shared_fields`` on top of the
current per-page merge, and reports — per fixture, per field — how many
null cells the backfill filled.

Run from repo root:

    uv run python scripts/bench_family_backfill.py

This is an exploratory script (not a permanent Quickstart entry point);
it stays in scripts/ until/unless the layer ships into the production
pipeline.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

from specodex.family_backfill import SHARED_FIELDS_BY_TYPE, backfill_shared_fields
from specodex.merge import merge_per_page_products
from specodex.models.motor import Motor

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_JSON = REPO_ROOT / "tests" / "benchmark" / "fixtures.json"
CACHE_DIR = REPO_ROOT / "tests" / "benchmark" / "cache"


def _load_fixture(slug: str) -> List[Motor]:
    cache_path = CACHE_DIR / f"{slug}.json"
    if not cache_path.exists():
        raise FileNotFoundError(f"no cached extraction for {slug} at {cache_path}")
    with cache_path.open() as fh:
        payload = json.load(fh)
    products: List[Motor] = []
    for raw in payload.get("extracted", []):
        if raw.get("product_type") != "motor":
            continue
        # Strip persistence-layer keys (PK/SK are computed properties on
        # ProductBase and can't be set directly via model_validate).
        cleaned = {k: v for k, v in raw.items() if k not in ("PK", "SK")}
        products.append(Motor.model_validate(cleaned))
    return products


def _null_counts(products: List[Motor], fields: List[str]) -> Dict[str, int]:
    counts: Dict[str, int] = {f: 0 for f in fields}
    for p in products:
        for f in fields:
            if getattr(p, f, None) is None:
                counts[f] += 1
    return counts


def _bench_one(slug: str) -> Tuple[str, Dict[str, Tuple[int, int]], int, int]:
    products = _load_fixture(slug)
    if not products:
        return slug, {}, 0, 0
    merged = merge_per_page_products(products)
    n = len(merged)
    motor_shared = sorted(SHARED_FIELDS_BY_TYPE["motor"])

    before = _null_counts(merged, motor_shared)
    backfill_shared_fields(merged)
    after = _null_counts(merged, motor_shared)

    per_field: Dict[str, Tuple[int, int]] = {
        f: (before[f], after[f]) for f in motor_shared
    }
    fields_recovered = sum(b - a for b, a in per_field.values())
    return slug, per_field, n, fields_recovered


def main() -> None:
    with FIXTURES_JSON.open() as fh:
        fixtures = json.load(fh)
    motor_slugs = [f["slug"] for f in fixtures if f["product_type"] == "motor"]

    print(f"Found {len(motor_slugs)} motor fixtures: {motor_slugs}\n")

    grand_total_filled = 0
    grand_total_cells = 0
    per_field_totals: Dict[str, Tuple[int, int]] = defaultdict(lambda: (0, 0))

    for slug in motor_slugs:
        slug, per_field, n_variants, recovered = _bench_one(slug)
        if not per_field:
            print(f"[{slug}] empty fixture, skipping\n")
            continue
        cells = n_variants * len(per_field)
        grand_total_cells += cells
        grand_total_filled += recovered

        print(f"=== {slug} ({n_variants} variants) ===")
        print(f"  field                          before  after  filled")
        for f in sorted(per_field):
            before, after = per_field[f]
            filled = before - after
            marker = " <-- " if filled > 0 else ""
            print(f"  {f:30s} {before:5d}  {after:5d}  {filled:5d}{marker}")
            b_total, a_total = per_field_totals[f]
            per_field_totals[f] = (b_total + before, a_total + after)
        print(f"  total nulls filled: {recovered} / {cells} cells\n")

    print("=== summary across all motor fixtures ===")
    print(f"  field                          before  after  filled")
    for f in sorted(per_field_totals):
        b, a = per_field_totals[f]
        filled = b - a
        marker = " <-- " if filled > 0 else ""
        print(f"  {f:30s} {b:5d}  {a:5d}  {filled:5d}{marker}")
    print(
        f"\n  Grand total: {grand_total_filled} null cells filled / "
        f"{grand_total_cells} (allowlisted-field x variant) cells"
    )


if __name__ == "__main__":
    main()
