# ACTUATOR_OPTIONS — show actuators as configurable series, not a wall of variant rows

> 🔴 needs sign-off — P1 shipped 2026-12-15 (#544, on staging): linear
> actuators and electric cylinders open collapsed by series. P0 unit
> normalization shipped 2026-12-15 (#547–#549, applied to dev and staging
> data, code on staging via #550).
> P2 scoped by Nick to IP only: `ip_rating` backfill applied to dev and
> staging 2026-12-15 (502 rows). Cleanroom, washdown and ATEX deferred.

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
- `ColumnHeader` and `FilterChip` need no change. The rule falls out of
  filtering rows before grouping. Header histograms and the toolbar's
  "N / M matching" still count rows.
- Tests: the tester pins the "one variant must satisfy all" rule,
  including the hostile case where lead A meets speed and lead B meets
  force, which must **not** match.

### P0 — series data quality, seen once P1 shipped

- **28 rows have no series** (TOYO 5, Tolomatic 23). Derive it from the
  part-number prefix where the catalog's naming makes that unambiguous.
  Dry-run on dev first.
- **Some IAI series are too broad to be useful:** "EC" covers the whole
  ELECYLINDER line (270 LA variants, 130 EC), "RCP6" has 106 and "RCS4" 102.
  A finer key, such as the model prefix before the lead suffix (`EC-S6`,
  `EC-WS10`), would give rows a buyer can compare.
- **Units — shipped 2026-12-15.** Stroke, min stroke, stroke increment,
  repeatability, screw diameter and (cylinder) backlash are typed
  `LengthMM`; lead is `ScrewLead` (mm); speed `LinearSpeed` (mm/s);
  acceleration `LinearAcceleration` (m/s², `G` × 9.80665). A value of the
  wrong quantity drops: linear speed in rpm, cylinder `noise_level` in
  mm/N·m/kg, `service_life` in kg/N, humidity in N. Stored rows were
  rewritten with `./Quickstart admin normalize-units --stage dev|staging
  --apply` (conditional per-attribute updates, idempotent). Not touched:
  50 rows that store a `{min, max}` on a scalar field (cylinder
  `max_axial_load`, `max_linear_speed`); that's a shape fix, not a unit
  one. `rated_voltage` `Vac`/`VAC` stays (AC vs DC is information).
  Applied: dev 473 rows, staging 483, 0 conflicts; a re-run plans 0.
  Left over: Tolomatic 22/25 cylinder strokes were extracted as `39.4 in`
  (the catalog's rounded imperial column), which converts to 1000.76 mm
  beside sibling rows at `1000 mm`, so those series show a near-duplicate
  range (`1000–1000.76`). On staging after the promotion (#550), no
  actuator or cylinder series row shows "varies"; Tolomatic IMA reads
  `76.2–450` mm.
  Tolomatic cylinder rows also look column-misaligned at extraction (the
  dropped noise/service-life values were torques and masses; IMA "speed"
  was motor rpm; IMA22–55 lead 0.1 mm). Worth a re-extract of those
  Tolomatic catalogs rather than more cleanup rules.

### P2 — environment first (Nick, 2026-12-15)

Nick: "Environment is important, protection of the environment and
against the environment." Two directions:

- **Against the environment** — ingress protection. `ip_rating` exists on
  both models but is thin: 36 of 1,562 actuators (all Tolomatic) and 309
  of 1,131 cylinders (Tolomatic, LinMot, Faulhaber) on dev. IAI sells
  dust/splash-proof variants as their own series (`RCP6W`, `RCP4W`,
  `RCP6SW`: 83 cylinder rows and 6 actuator rows) and none carry an IP
  value.
- **Of the environment** — cleanroom. `cleanroom_class` is a free string on
  `LinearActuator` only: 10 rows, all Tolomatic, 4 of them the garbage
  value `"N"`. IAI's `*CR` series (`RCP4CR`, `RCP5CR`, `RCP6CR`, `RCS3CR`,
  `RCS3PCR`, `RCS4CR`: 106 actuator rows) carry nothing.

**IP backfill — done 2026-12-15 (Nick: "just IP for now").** 502 rows on
dev and staging (342 from the model's own spec page, 160 from a
series-wide statement). By vendor: IAI 290, Festo 102, Thomson 91,
Parker 19; LinTech and TOYO 0. Rules, all required:

- only pages whose text layer prints an IP code are read; a row reads the
  IP pages that name its own model code as a whole token (`RCP6-RA4C` does
  not match `RCP6W-RA4C`);
- two Gemini reads agree, the code is printed on the page, the quoted
  snippet is on the page;
- the code is on a page naming the row's model, or — only for series the
  catalog never breaks out per model (Festo/Parker technical-data tables)
  — on a page naming the series and no sibling series or specific model;
- several codes (static/dynamic, with/without a seal) → the lowest.

A blind audit of 40 stratified rows read straight from the PDFs agreed on
38. Festo ESBF (the IP65 belongs to the `-S1` food-zone variant; standard
is IP40) and LinTech 610 (IP30 is both "option" and "standard feature")
are excluded. Most remaining gaps are honest: standard IAI and TOYO
models print no IP code. Driver: `outputs/ip_backfill/ip_backfill.py`
(gitignored). Its re-run on a filled table plans 0.

IP Rating is reachable from "+ Add Spec" on both types; it is not a
default column (coverage ~15–23%).

Deferred until Nick names them again:

1. `cleanroom_iso_class: Optional[int]` (ISO 14644-1, 1–9; lower is
   cleaner) on both models, converted from what the vendor prints:
   "ISO Class 5" → 5; US Fed-Std-209E "Class 10/100/1000" → ISO 4/5/6.
   The filter is "ISO class ≤ N". The free-string `cleanroom_class` stays
   until the backfill has run, then goes (that removal is Nick's call).
2. Backfill `ip_rating` and `cleanroom_iso_class` with the stroke-backfill
   pattern: two agreeing Gemini reads per series, every value checked
   against the page's text layer, conditional updates on dev, then
   staging. Series names (`CR`, `W`) pick the pages to read; they are not
   the evidence.
3. Each new field goes in `quality._META_FIELDS` in the same PR (#541).

The spec-neutral list fields below come after environment:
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

1. **Rollup default — answered (Nick, 2026-12-15): open collapsed by
   series.** There's no flat toggle; each series expands in place.
2. **P2 field list — answered (Nick, 2026-12-15): environment first,**
   both protection of the environment (cleanroom) and against it (IP).
3. **P0 — answered (Nick, 2026-12-15): normalize units.** Shipped. Filling
   missing series and splitting coarse IAI series stay open.
4. **P2 environment shape — answered (Nick, 2026-12-15): "just IP for
   now".** IP backfill done; `cleanroom_iso_class`, washdown / food-grade
   and ATEX wait.

## Triggers

`specodex/models/{linear_actuator,electric_cylinder}.py`,
`specodex/relations.py:compatible_actuators`,
`app/backend/src/routes/relations.ts`, actuator filters in
`app/frontend/src/types/filters.ts`. The user asks "series view",
"group by series", "configurable", "lead options", "variants", "brake
option".
