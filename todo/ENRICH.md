# ENRICH — cross-page shared-field recovery for catalog ingest

**Status (2026-05-10):** prototype on `experiment/motor-shared-field-backfill-20260510` (commits `f8957e4` + `95622bb`); needs production wire-up + bench coverage past motors before landing.

## Premise

The per-page extraction pipeline does well on **per-variant** specs that live in spec-table cells (rated voltage, torque, current). It does poorly on **family-shared** specs that catalogs print **once** at the front or back and never repeat on the per-variant detail pages: IP rating, frame size, motor mount pattern, warranty, certifications, release year. `page_finder` ranks those intro / spec-summary pages low (no dense parameter table), so they never make it into the per-page LLM call, and every variant in the family ends up null on the field.

Two complementary recovery layers fix this without re-feeding the whole catalog to Gemini:

* **Pass A — `family_backfill.py`.** Deterministic, no LLM. After `merge_per_page_products`, group records by `(manufacturer, product_family, product_type)`. For each allowlisted shared field, fill nulls **only when every non-null sibling agrees** on a single value. Never overwrites; logs conflicts. Allowlist is per product type in `SHARED_FIELDS_BY_TYPE`.
* **Pass B — `field_recovery.py` + `field_recovery_live.py`.** Keyword-driven page selector + focused Gemini call. For each field still null after pass A, scan PDF text for literal keyword hits (e.g. `ip_rating` → "IP65", "ingress protection"; `warranty` → "warranty", "limited warranty"). Slice PDF down to matched pages (PyMuPDF `insert_pdf`), build a partial Pydantic model with just the missing fields, request **one** Gemini call with strict "no inference, null otherwise" prompt + per-field page hints. Cap: ≤10 pages per family, ≤3 per field.

The user constraint that drove pass B: *"ONLY look again at pages that have a text match against the schema. This is not a deep, wide search but rather a target, specific confident second look at areas where there's high confidence of data."* — the keyword map is the literal embodiment of that rule.

## Relationship to existing "second look" patterns

The `specodex/double_tap/` verifier loop (PR #91) is **field-level** and **variant-bound**: "the catalog has variant X, the first pass got X's torque but left X's encoder field hollow, re-extract X's encoder with a primed prompt." It assumes the spec is *somewhere we already looked*.

ENRICH is **page-level** and **family-scoped**: "the entire family is null on `ip_rating`; the keyword 'IP65' appears on pages 1, 3, 4 we never sent; ask Gemini for the family-wide value from those pages."

Run order on every ingest, once productionized:

1. Per-page extraction → `merge_per_page_products`.
2. **Pass A (family_backfill)** — sibling consensus fill.
3. **`double_tap` verifier loop** — variant-level re-extraction.
4. **Pass B (field_recovery)** — focused re-look at unseen pages for shared fields.
5. Quality gate → DB write.

None of the four steps overlap; each fills a different failure-mode pocket.

## Live results on the three motor fixtures

Pass A (`scripts/bench_family_backfill.py`, cache-only): 0/252 cells filled. The motor fixture catalogs miss shared fields *uniformly* across every variant in a family — there's no sibling with the value to draw consensus from. Pass A is correct and well-tested; the *patchy* failure mode it targets just doesn't manifest in the motor catalogs we have. **Action item: bench pass A on contactor / drive catalogs where per-variant patchy nulls should be more common.**

Pass B live (`scripts/recover_motor_fields_live.py`, full sweep):

| Fixture                       | Variants | Pages | Sliced  | Recovered                        | Touched | Cost     |
|-------------------------------|---------:|------:|--------:|----------------------------------|--------:|---------:|
| nidec-d-series-frameless      |     5    |   14  |  1 ( 7%) | `warranty = 1 year`             |    5/5  | $0.00022 |
| omron-g-series-servo-motors   |    13    |   10  |  4 (40%) | `ip_rating = 65`                |   13/13 | $0.00048 |
| orientalmotor-nx-series       |    10    |   49  |  3 ( 6%) | (correctly nothing — see below) |    0/10 | $0.00037 |

**Total LLM spend: $0.00108** for the full motor sweep. Cost discipline holds — a 49-page catalog became a 3-page focused call, not a re-feed of the whole document.

## Real Gemini failure modes guarded against (with regression tests)

Both surfaced during the live sweep:

1. **String `"null"` / `"N/A"` / `"TBD"` instead of JSON null.** When Gemini can't find a field on the provided pages, it sometimes emits the literal text. Bypasses `Optional[str]` validation; would write `"null"` into every family record. Filtered via `is_placeholder` (the same coercer used by `ProductBase.PlaceholderSanitizedStr`). Caught on orientalmotor's `frame_size` — Gemini correctly recognized frame_size varies per variant in the NX series and tried to return null, but emitted the literal text.
2. **Schema-empty objects.** When the response schema requires a nested object and the catalog page doesn't have the data, Gemini fills the schema with every leaf null/`"unknown"` instead of returning JSON null at the field level. Passes Pydantic validation. Filtered via new `_is_empty_object` helper. Caught on omron's `encoder_feedback_support` — first call recovered a useful value with verbatim `raw` quote; second call (different day, same page slice) returned the all-null stub.

Tests in `tests/unit/test_family_backfill.py` (13 cases) and `tests/unit/test_field_recovery.py` (18 cases). 31 total, all green.

## To-do (in dependency order)

### P0 — unlocks the rest

* **Wire pass A + pass B into `specodex/scraper.py`** behind a feature flag (`SPECODEX_FIELD_RECOVERY=1`, mirroring the existing `SPECODEX_DOUBLE_TAP=1`). Insertion point is right after `parsed_models = merge_per_page_products(parsed_models)` at line 879. Order: pass A → pass B → existing double_tap → quality gate → DB write. Telemetry into the ingest-log row (fields recovered, pages used, tokens consumed). **Open a board card** alongside this PR.

### P1 — extends the data quality lift

* **Run pass A on contactor + drive fixtures.** Mitsubishi contactor catalog and `j5-filtered` drive are likely candidates for the patchy failure mode pass A actually targets. Update `scripts/bench_family_backfill.py` to parameterize by product_type and add the contactor / drive cases.
* **Expand `SHARED_FIELDS_BY_TYPE`** for `drive`, `gearhead`, `contactor`, `electric_cylinder`, `robot_arm`. Currently hand-curated for `motor`; `drive` and `gearhead` have stub allowlists; the rest are empty. Each new type needs the allowlist, the keyword map in `FIELD_KEYWORDS`, and a bench fixture exercise.
* **Tighten the partial-schema response** so Gemini stops filling empty stubs. Two options worth trying:
  * Emit each field as a separate top-level key with explicit `nullable: true` in the Gemini schema (instead of letting the partial inherit nested Pydantic shapes — Gemini's known to dodge nullability when the schema asks for an object).
  * Shorten the prompt's "if unsure, return null" rule and put it BEFORE the per-field hints, not after.

  `_is_empty_object` is a backstop; preventing the stub upstream is cheaper.
* **Telemetry surface in godmode.** Add `pass_a_fields_filled`, `pass_b_fields_recovered`, `pass_b_pages_used`, `pass_b_input_tokens`, `pass_b_output_tokens` to the ingest-log row, surface in the godmode panel alongside the existing double_tap counters. The numbers tell us when to widen the keyword map vs the field allowlist vs revisit the page selector.

### P2 — nice-to-haves

* **Move pass A + B into `specodex/double_tap/` as `passes/family.py` and `passes/field_recovery.py`** if/when the namespace grows past three modules. For now the flat layout is fine — premature refactor.
* **Unit-test gate that fails CI when a new product type is added to `ProductType` without a `SHARED_FIELDS_BY_TYPE` entry.** Mirrors the schema-compat snapshot drift gate. Cheap to write; prevents the silent-skip pattern (where pass A noops because the type isn't in the map).
* **Cross-page recovery for non-shared fields** — e.g. some catalogs print torque curves on a page distinct from the parameter table, and the per-page extractor misses the curve's peak/rated values. Would need a per-variant variant of pass B (not family-level), and a different prompt. **Not** in scope for ENRICH; would belong in a follow-on doc.

## Files (on `experiment/motor-shared-field-backfill-20260510`)

```
specodex/family_backfill.py            pass A core
specodex/field_recovery.py             pass B page selector
specodex/field_recovery_live.py        pass B live extraction + filters
tests/unit/test_family_backfill.py     pass A unit tests (13)
tests/unit/test_field_recovery.py      pass B unit tests (18)
scripts/bench_family_backfill.py       pass A cache-only bench
scripts/preview_recovery_pages.py      pass B dry-run preview
scripts/recover_motor_fields_live.py   pass B live sweep + report
outputs/passb-motor-sweep-20260510.json  full live sweep result
```

## Linked board card

None yet — open one alongside the wire-up PR. Title: `ENRICH: cross-page shared-field recovery (passes A+B)`. Body: `Doc: todo/ENRICH.md`.
