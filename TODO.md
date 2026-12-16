# TODO

Questions and tasks for Nick that agents can't decide alone. The backlog proper is `todo/` (one file per area); this file is the decision inbox. Answer with an `answer:` line under the item.

## Open questions for Nick

- [x] **envelope-extract: what accuracy policy for backfilled dimensions?** — `todo/DIMENSIONS.md` Phase 2 reads L/W/H + weight off datasheet pages. A dry run on 2026-11-24, checked by hand against the source PDFs: weights correct (14/14 on Apex AB/ABR); simple inline motors correct (Yaskawa SGMGV-05D: L 179, □90); gearheads wrong (Apex AB090 length read as the Ø80 pilot instead of L2+L8 = 126.5; ABR090 right-angle height read as 100 instead of ~200). Nothing has been written to any table. Code: branch `feat/envelope-extract-20261124`, worktree `.claude/worktrees/envelope`, `./Quickstart envelope-extract --plan` (1,326 datasheets / 31,884 rows on dev).
      needs: Nick's call on how wrong "approximate" may be
      result: envelope-extract ships as a PR and runs with --apply on dev + staging
      options: A (recommended) weight for all types now + dims only where two independent Gemini passes agree within 10% per axis, rest withheld (~2x Gemini, ~$50 total) | B single-pass dims everywhere as approximate, source page linked in the detail modal | C dims for motors + drives only, gearheads/actuators withheld
      est: 3h
      difficulty: med
      id: envelope-dims-accuracy-policy
      asked: 2026-11-24
      by: claude session (dimensions)
      resolved: 2026-11-25 — Nick chose A in session. Shipped #508–#511; applied to dev (4,459 rows) and staging (1,897 rows). Coverage and accuracy notes in todo/DIMENSIONS.md Phase 2.

- [x] **Phase 3 interface dims: what agreement tolerance?** — Shaft, collet bore, pilot and thread values will be stored only when a standard table and the drawing agree, or two independent reads agree. Otherwise they're withheld behind a "see drawing p.N" link. Is 0.05 mm the right agreement tolerance, or must values match exactly to the printed precision?
      needs: Nick's call
      result: tolerance constant fixed in the Phase 3 cross-check
      options: 0.05 mm | exact to printed precision
      depends: envelope-dims-accuracy-policy
      id: interface-dims-tolerance
      asked: 2026-11-24
      by: claude session (dimensions)
      answer: exact match to the printed precision
      resolved: 2026-12-12 — Nick chose exact in session. Recorded in todo/DIMENSIONS.md Phase 3; nothing built yet.

- [ ] **Keep or kill the BREAKING motor-type / fieldbus harmonization?** — `todo/SCHEMA_BREAKING_HARMONIZE.md` (README row 8) would unify three incompatible motor-type vocabularies (`Motor.type`, `ElectricCylinder.motor_type`, `LinearActuator.motor_type`) into one `MotorTechnology` literal, and make `ElectricCylinder.fieldbus` a `List[CommunicationProtocol]` like `Drive.fieldbus`. Nothing is built: no `MotorTechnology` in `specodex/models/` and no harmonize CLI. Signing off means writing the CLI, dry-running on dev, then rewriting rows (including prod, which is Nick's `admin promote` call). Until rows are rewritten, deserialisation silently drops old-format rows, so the order matters. The only payoff is one cross-type "motor technology" filter.
      options: Keep, schedule — write CLI + dry-run on dev, apply dev/staging, you promote to prod | Keep, defer — leave the doc, drop the "needs sign-off" flag until a user asks for a cross-type motor filter | Kill — delete the doc and README row 8; the three vocabularies stay as they are
      recommend: Kill — it has sat since 2026-05 with no user asking for the cross-type filter, and it rewrites prod rows for a cosmetic gain. Recoverable from git if the need appears.
      stakes: low if killed (a filter gap, nothing breaks). High if approved carelessly: applying the literal before the rows are migrated silently hides rows from the API.
      est: 6h
      difficulty: high
      id: signoff-schema-harmonize
      asked: 2026-12-16
      by: loose-ends session

- [ ] **Keep or kill PAYGATE, the per-query Stripe charge for API keys?** — `todo/PAYGATE.md`. Code is complete and in test mode: key minting, key verify, a metering hook on `/api/v1/search` and `/api/v1/relations/*` in both Express and FastAPI, about 50 tests. It is dormant until a Stripe Meter and metered Price exist and `STRIPE_QUERY_PRICE_ID` is set on the billing Lambda. There is no Stripe live usage, and prod is a free public catalog (~39.7k products) with no paying users. Activating it means Stripe dashboard work, re-checkout of existing subscribers, and a separate live-mode decision. Dormant code costs nothing at runtime, but it is an unused surface on the read API (fail-open on billing outage).
      options: Keep dormant — leave as is, revisit when there is a paying-customer plan | Activate in test mode — you create the Meter + Price, set the env var, mint a key, verify metering in the Stripe test dashboard | Kill — revert the paygate middleware and key routes from both backends and delete the doc
      recommend: Keep dormant — it is already built and inert, killing it costs a revert PR, and nothing here forces a decision until the catalog is monetised. Drop the "needs sign-off" flag so it stops reading as a pending item.
      stakes: low either way; it only gets worse if it keeps rotting next to a moving API (FastAPI v2 mirror must be kept at parity).
      est: 1h
      difficulty: low
      id: signoff-paygate
      asked: 2026-12-16
      by: loose-ends session

- [ ] **What data-quality bar must commercial data (price, lead time, warranty) meet before its UI comes back?** — `todo/COMMERCIAL.md`. The Phase 3 UI (Price and Lead Time columns, balance toggle, stocked filter, confidence chips) was pulled in #341 on 2026-07-24 because the data was too poor. Phases 1, 2 and 4 (schema, inference engine, vendor-facts registry) stay in place and keep writing; the vendor drawer stays (#342). The doc says not to re-ship the UI until you agree a bar, and no bar has been written. As of the 2026-05 field audit `msrp` covered ~4% of rows and `lead_time`/`warranty` were never populated; I did not re-measure today.
      options: Set a bar — e.g. a minimum fill rate and a minimum listed-or-high confidence share per product type before its column returns (you pick the numbers) | Park — leave the UI off and the pipeline writing, move this doc to `todo/longterm/` | Kill — stop the commercial pipeline writes and archive the doc
      recommend: Park — the data is the blocker, not the UI, and the registry and inference work is already merged and harmless. Moving it to `todo/longterm/` makes it inert until you name it, which matches how you treat the other speculative docs.
      stakes: if it keeps sitting, the pipeline keeps spending Gemini/Serper money filling fields nobody sees. If a bar is set too low, estimated prices show up looking like facts.
      est: 2h
      difficulty: med
      id: signoff-commercial
      asked: 2026-12-16
      by: loose-ends session

- [ ] **Close the stale "needs sign-off" flag on UI_CLEANUP Phase 2?** — `todo/README.md` (~line 193) still lists the per-column inline filter header as "🔴 needs sign-off", but `todo/UI_CLEANUP.md` records that you chose direction A (popover per column) on 2026-09-13, and S1 (header popovers) and S2 (sparse columns hidden by fill rate) both shipped that day (last doc commit: #425). The only open piece is S3, a real mobile layout (390 px is still marked not done; header is 78 px against a 56 px target). So the decision exists and the README row is out of date.
      options: Clear the flag — fix the README line to "decided A, S1/S2 shipped, S3 mobile open" | Clear and queue S3 — same, plus a task card for the mobile layout | Reopen — you want to revisit A vs B vs C after living with it
      recommend: Clear and queue S3 — the decision is recorded and shipped, so the flag is wrong; mobile is the one remaining exit criterion and is ordinary frontend work.
      stakes: low; a stale flag makes the board look like work is blocked when it is not.
      est: 4h
      difficulty: med
      id: signoff-ui-cleanup-phase2
      asked: 2026-12-16
      by: loose-ends session

- [ ] **Deploy the FastAPI /api/v2 backend alongside Express (PYTHON_BACKEND Phase 1 deploy)?** — `todo/PYTHON_BACKEND.md`. The port is code-complete (PRs #205–#215). The doc and README row 15 call the CDK change "draft #212" and say to review and merge it, but #212 is already MERGED (checked today), so that step is done. The CDK `ApiPyHandler` is conditional: it only appears if `app/backend_py/dist/` exists, so the deploy step is `./Quickstart build-backend-py` and then a deploy, and it adds a Lambda at `/api/v2/*` on the shared table. I have not confirmed whether v2 is currently deployed to any stage: staging answers 401 behind its access gate, and I could not reach prod from here. Touches infra, so I will not run it unasked.
      options: Deploy to staging first — build, push through the dev to staging promotion, run the contract tests against v2, soak | Deploy staging and prod together once staging smoke passes | Shelve — nothing is gained until a reason to leave Express exists; mark the port parked | Kill the port — delete `app/backend_py/` and the conditional CDK block
      recommend: Shelve — v2 only pays off if you want Python end to end, and it doubles the surface to keep at parity (paygate, relations, product changes) while v1 serves every user. If you do want it, staging-first is the only sane path.
      stakes: if it keeps sitting, every v1 change must be mirrored into an undeployed port, or v2 rots and the "code-complete" claim goes false.
      needs: Nick runs or approves the deploy; confirm whether `/api/v2` is already live on staging
      est: 3h
      difficulty: med
      id: signoff-v2-deploy
      asked: 2026-12-16
      by: loose-ends session

- [ ] **Flip the frontend to v2 (PYTHON_BACKEND Phase 2 cutover)?** — `todo/PYTHON_BACKEND.md`. This sets `VITE_API_VERSION=v2` in `app/.env.dev`, then `app/.env.prod` (both are `v1` today) and redeploys the frontend. Per your 2026-05-14 answers it is a full cutover with no canary, with the kill-switch being a flip back to `v1` and a redeploy. Exit bar: 7 days of prod on v2 with error rate at or below v1, smoke green, zero v2 incidents. It cannot start until v2 is deployed and `tests/staging/` plus `tests/post_deploy/` pass against it. Phase 3 (deleting Express) is gated on this.
      options: Cut over dev, then staging, then prod after soak | Cut over dev and staging only, leave prod on v1 | Don't cut over — stay on Express (pairs with shelving or killing v2 above)
      recommend: Don't cut over — it follows the v2 deploy card, and v1 is stable and serving; cutover adds risk with no user-visible gain.
      stakes: a premature flip pushes 39.7k-product listing traffic through an unsoaked backend (the earlier 6 MB response-cap bug was found this way on v1). Leaving it open keeps Phase 3 and the Rust-to-Python billing swap blocked.
      depends: signoff-v2-deploy
      est: 2h
      difficulty: med
      id: signoff-v2-cutover
      asked: 2026-12-16
      by: loose-ends session
