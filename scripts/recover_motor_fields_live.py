"""Live pass-B test on the motor fixtures.

For each motor fixture:
  1. Load cached extraction → Motor records.
  2. Run pass A (family_backfill) — should be a no-op for these fixtures.
  3. Identify allowlisted shared fields still null on any record.
  4. Run pass B live (recover_fields_for_family) against the source PDF.
  5. Report what was recovered, tokens used, and rough cost.

Costs Gemini money (Gemini 2.5 Flash pricing as of late 2025: ~$0.30 /
1M input, ~$2.50 / 1M output). With 4-page page subsets and tiny outputs,
each call is well under a cent.

Run:  uv run python scripts/recover_motor_fields_live.py
Dry:  uv run python scripts/recover_motor_fields_live.py --dry-run
One:  uv run python scripts/recover_motor_fields_live.py --only omron-g-series-servo-motors
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Set

from dotenv import load_dotenv

from specodex.family_backfill import SHARED_FIELDS_BY_TYPE, backfill_shared_fields
from specodex.field_recovery_live import recover_fields_for_family
from specodex.merge import merge_per_page_products
from specodex.models.motor import Motor

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_JSON = REPO_ROOT / "tests" / "benchmark" / "fixtures.json"
CACHE_DIR = REPO_ROOT / "tests" / "benchmark" / "cache"
PDF_DIR = REPO_ROOT / "tests" / "benchmark" / "datasheets"

# Gemini 2.5 Flash pricing (USD per 1M tokens), late-2025 published rates.
PRICE_INPUT_PER_M = 0.30
PRICE_OUTPUT_PER_M = 2.50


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
    null_fields: Set[str] = set()
    for f in SHARED_FIELDS_BY_TYPE["motor"]:
        for p in products:
            if getattr(p, f, None) is None:
                null_fields.add(f)
                break
    null_fields.discard("product_family")
    return null_fields


def _group_by_family(products: List[Motor]) -> Dict[tuple, List[Motor]]:
    groups: Dict[tuple, List[Motor]] = defaultdict(list)
    for p in products:
        key = (
            (p.manufacturer or "?").lower(),
            (getattr(p, "product_family", None) or "?").lower(),
        )
        groups[key].append(p)
    return groups


def _format_value(v: object) -> str:
    if hasattr(v, "model_dump"):
        return json.dumps(v.model_dump(mode="json"), default=str)  # type: ignore[attr-defined]
    return repr(v)


def _run_one(slug: str, fixture: dict, api_key: str, dry_run: bool) -> dict:
    pdf_name = fixture["pdf"]
    pdf_path = PDF_DIR / pdf_name
    if not pdf_path.exists():
        print(f"[{slug}] SKIP — PDF missing at {pdf_path}\n")
        return {}

    products = _load_motors(slug)
    if not products:
        print(f"[{slug}] SKIP — no motor records cached\n")
        return {}

    merged = merge_per_page_products(products)
    backfill_shared_fields(merged)
    null_fields = _still_null_fields(merged)
    if not null_fields:
        print(f"[{slug}] DONE — every allowlisted field already filled after pass A\n")
        return {}

    print(f"=== {slug} ({len(merged)} variants) ===")
    print(f"  PDF: {pdf_path.name}")
    print(f"  Fields still null after pass A: {sorted(null_fields)}")

    pdf_bytes = pdf_path.read_bytes()
    families = _group_by_family(merged)
    print(f"  Families: {len(families)}")

    fixture_summary = {"slug": slug, "families": []}

    for fam_key, fam_products in families.items():
        fam_null_fields = sorted(
            f
            for f in null_fields
            if any(getattr(p, f, None) is None for p in fam_products)
        )
        if not fam_null_fields:
            continue

        print(f"\n  -- family: {fam_key} ({len(fam_products)} variants) --")
        print(f"     attempting: {fam_null_fields}")

        result = recover_fields_for_family(
            pdf_bytes,
            fam_products,
            fam_null_fields,
            api_key,
            dry_run=dry_run,
        )
        fixture_summary["families"].append(result.as_dict())

        if result.error:
            print(f"     error: {result.error}")
            continue
        print(f"     pages used (1-idx): {result.pages_used}")
        if dry_run:
            print("     dry-run — no LLM call")
            continue

        if result.fields_recovered:
            for f, v in result.fields_recovered.items():
                print(f"     RECOVERED  {f:30s} = {_format_value(v)}")
        if result.fields_returned_null:
            print(
                f"     null      {len(result.fields_returned_null)} field(s): "
                f"{result.fields_returned_null}"
            )
        cost = (
            result.input_tokens / 1_000_000 * PRICE_INPUT_PER_M
            + result.output_tokens / 1_000_000 * PRICE_OUTPUT_PER_M
        )
        print(
            f"     tokens: in={result.input_tokens} out={result.output_tokens} "
            f"cost~=${cost:.5f}"
        )
        print(f"     products touched: {result.products_touched}/{len(fam_products)}")

    print()
    return fixture_summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="No Gemini calls")
    parser.add_argument("--only", help="Run a single fixture by slug")
    parser.add_argument("--out", type=Path, help="Write JSON summary here")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    load_dotenv(REPO_ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key and not args.dry_run:
        print(
            "error: GEMINI_API_KEY not set (use --dry-run to skip the LLM call)",
            file=sys.stderr,
        )
        return 2

    with FIXTURES_JSON.open() as fh:
        fixtures = json.load(fh)
    motor_fixtures = [f for f in fixtures if f["product_type"] == "motor"]
    if args.only:
        motor_fixtures = [f for f in motor_fixtures if f["slug"] == args.only]
        if not motor_fixtures:
            print(f"error: no motor fixture with slug {args.only!r}", file=sys.stderr)
            return 2

    print(
        f"Running pass-B {'(dry-run)' if args.dry_run else 'LIVE'} against {len(motor_fixtures)} fixture(s)\n"
    )

    summaries = []
    for fix in motor_fixtures:
        s = _run_one(fix["slug"], fix, api_key, dry_run=args.dry_run)
        if s:
            summaries.append(s)

    total_in = sum(
        f.get("input_tokens", 0) for s in summaries for f in s.get("families", [])
    )
    total_out = sum(
        f.get("output_tokens", 0) for s in summaries for f in s.get("families", [])
    )
    total_cost = (
        total_in / 1_000_000 * PRICE_INPUT_PER_M
        + total_out / 1_000_000 * PRICE_OUTPUT_PER_M
    )
    if total_in or total_out:
        print(f"=== totals: in={total_in} out={total_out} cost~=${total_cost:.5f} ===")

    if args.out:
        args.out.write_text(json.dumps(summaries, indent=2, default=str))
        print(f"\nSummary written to {args.out}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
