# ACTUATOR_OPTIONS — show actuators as configurable series, not a wall of variant rows

> 🔴 needs sign-off — proposal written 2026-12-15 after the stroke-range
> change (#540/#541). Stroke shipped; the open questions at the bottom
> decide the rest.

## Why

Linear actuators and electric cylinders are bought as a **series plus
order-code choices**: stroke, lead, motor or motor adapter, brake,
encoder, guide or cover, cable length. Stroke is now a range
(`min_stroke ≤ N ≤ stroke`, increment shown but not enforced). The
other choices still turn into extra rows: every lead × motor
combination the catalog tabulated is its own product.

What products-dev holds (2026-12-15): 2,693 actuator/cylinder rows in
399 `(manufacturer, series)` groups. 283 of those groups have more than
one row. In 162 groups the rows differ by lead, and in 45 by rated
power. IAI is the extreme case: 1,236 rows across 26 series. A user
filtering for "≥ 300 mm/s, ≥ 20 kg, 600 mm stroke" gets back a dozen
rows of one series and has to work out that they are the same thing
with a different screw.

## The constraint that shapes the design

**Lead is not an independent option.** Speed, push force, payload and
often maximum stroke (critical speed) change with lead. "IAI RCS2 —
leads 3/6/12 mm, speed up to 800 mm/s, payload up to 40 kg" is a false
promise: the 800 mm/s and the 40 kg come from different leads. So
lead, and motor wherever it changes force or speed, has to stay a
**row axis**: one row per orderable spec-bearing variant, as it is
today.

Options that **don't** change the spec table (brake, cable length,
cover, motor-mount orientation, home position) are a different kind.
They belong on the row as lists, not as more rows.

So the proposal is **rows stay variants; the UI rolls them up by
series; spec-neutral options become list fields.**

## Plan

### P1 — series rollup in the products view (frontend only, no schema)

- Group rows by `(manufacturer, series)`. `series` is set on 2,665 of
  2,693 rows; the 28 without one are TOYO (5) and Tolomatic (23). Those
  rows stay ungrouped, or P0 below fills them.
- A collapsed series row shows each spec as the range across its
  variants (`lead 3–12 mm`, `speed 200–800 mm/s`) and the count of
  variants. Expanding it shows today's rows.
- **Filter semantics: a series matches when at least one of its
  variants matches every active filter.** It does not match when the
  filters are only met across different variants. This is the
  lead-coupling rule above, made executable. Expanding the series shows
  only the variants that matched.
- The stroke filter keeps its range rule per variant (#540).
- Mirror the rule in `ColumnHeader` (products) and check whether
  `FilterChip` (datasheets) needs it; see memory on the two filter
  UIs.
- Tests: the tester pins the "one variant must satisfy all" rule,
  including the hostile case where lead A meets speed and lead B meets
  force, which must **not** match.

### P0 (optional, before P1) — fill `series` on the 28 rows that lack it

Derive it from the part-number prefix where the catalog's naming makes
that unambiguous. Dry-run on dev first. This is small and only matters
if those rows should roll up.

### P2 — spec-neutral options as list fields

Candidates, each optional on `LinearActuator` and `ElectricCylinder`.
Each one goes in `quality._META_FIELDS` in the same PR, because a new
optional field lowers every row's score (#541):

- `brake_option: Optional[Literal["standard", "optional", "none"]]`
- `motor_orientations: Optional[List[Literal["inline", "parallel_left", "parallel_right", "parallel_top", "parallel_bottom"]]]`
- `cable_lengths: Optional[List[Length]]`
- `encoder_feedback_support` already exists as a list on
  `LinearActuator` (a single value on `ElectricCylinder`). Harmonizing
  that is [SCHEMA_BREAKING_HARMONIZE.md](SCHEMA_BREAKING_HARMONIZE.md)'s
  territory, not this doc's.

Filter rule: "row offers X". The order-code letters stay out: they are
per-vendor, and CONFIGURATOR_HARVEST owns order codes.

Backfill uses the stroke-backfill pattern: two agreeing Gemini reads per
row, every value checked against the page's text layer, and a
conditional update of only the new attributes, on dev and then staging.
The driver is `outputs/vendor_ingest/stroke_backfill.py`, which is
gitignored; generalize it into `specodex/` only if P2 is approved.

### P3 — requirements matching on series (BUILD)

`compatible_actuators` (Python and Express) returns series with the
matching variants nested under them, using the P1 rule. This feeds
[BUILD.md](BUILD.md)'s requirements-first page. Payload and speed
requirements could be checked against lead-specific speed/payload
curves, but those curves are charts, not tables. That is out of scope
until the rest of this ships.

## Not in scope

- Order-code synthesis or parsing: see
  [CONFIGURATOR_HARVEST.md](CONFIGURATOR_HARVEST.md) and the shipped
  `configuratorTemplates.ts`.
- `todo/longterm/CONFIGURATION.md` (the configurator-architecture
  rethink) is related but inert until named. This doc doesn't depend on
  it.
- Other product types (motors with brake/encoder options, gearheads
  with ratio lists). If P1's rollup works for actuators it generalizes
  by `series`, but that's a separate call.

## Open questions for Nick

1. **Rollup default:** should the products view open collapsed by series
   (recommended: 2,693 rows become about 400 cards), or keep rows flat
   with a "group by series" toggle?
2. **P2 field list:** are brake / motor orientation / cable length the
   right first three? Or is there an option you filter on in practice
   (cleanroom, IP variant, guide type) that should come first?
3. **Is P0 worth doing,** or should the 28 series-less rows stay
   ungrouped?

## Triggers

`specodex/models/{linear_actuator,electric_cylinder}.py`,
`specodex/relations.py:compatible_actuators`,
`app/backend/src/routes/relations.ts`, actuator filters in
`app/frontend/src/types/filters.ts`. The user asks "series view",
"group by series", "configurable", "lead options", "variants", "brake
option".
