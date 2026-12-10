# Documentation index

Most of these are dated, point-in-time documents, not living references —
check the date and status line at the top of each before trusting a specific
claim against current code. Where a doc's own status looks stale, that's
noted below rather than silently corrected, since confirming it properly
means checking against current code, not just the doc.

## Start here

- [TRANCHE-1-HANDOVER-2026-10-03.md](TRANCHE-1-HANDOVER-2026-10-03.md):
  publication state, recovery commands, validation evidence and the production
  checkpoint for the first priority tranche.
- [PRIORITY-WORK-PLAN-2026-10-03.md](PRIORITY-WORK-PLAN-2026-10-03.md):
  proposed three-tranche delivery plan for refresh reliability, query costs
  and measured storage improvements, with model and session recommendations.
- [TRANCHE-2-MEASUREMENTS-2026-10-04.md](TRANCHE-2-MEASUREMENTS-2026-10-04.md):
  preserved read statistics, bounded query plans and proposed scope before
  Tranche 2 implementation.
- [TRANCHE-2-LOCAL-HANDOVER-2026-10-04.md](TRANCHE-2-LOCAL-HANDOVER-2026-10-04.md):
  local implementation, result comparisons, index costs, checks and the
  production release gate for Tranche 2.
- [TRANCHE-2-RELEASE-RECORD-2026-10-06.md](TRANCHE-2-RELEASE-RECORD-2026-10-06.md):
  production release evidence for Tranche 2: gate sweep, migration sequence,
  R5 equivalence and timing comparison, and open checks.
- [PROJECT-AND-DATABASE-REVIEW-2026-10-03.md](PROJECT-AND-DATABASE-REVIEW-2026-10-03.md):
  codebase and live database review covering refresh reliability, storage and
  bloat, indexes, query costs, owner-data controls and prioritised improvements.
- [DOCUMENTATION-AUDIT-2026-09-05.md](DOCUMENTATION-AUDIT-2026-09-05.md):
  repository-wide audit of all tracked Markdown: current authority, stale
  status claims, historical records and the product decisions that remain.
- [`../README.md`](../README.md) — project overview, the scan pipeline, repo
  layout, configuration and running instructions.
- [`../apps/web/README.md`](../apps/web/README.md) — Next.js/Supabase app:
  local dev, checks, owner bootstrap, Vercel release.
- [`../AGENTS.md`](../AGENTS.md) — operational rules for anyone (human or
  agent) making changes here, distilled from real incidents.
- [PERFORMANCE-DATA-BRANCH-VALIDATION.md](PERFORMANCE-DATA-BRANCH-VALIDATION.md)
  — protected Supabase data-branch setup and release gate for read-model
  performance changes.

## Design decisions and specs

Living-ish references for how things are meant to work. Still check them
against the current migrations/code for anything load-bearing.

- [ADR-001-single-owner-application.md](ADR-001-single-owner-application.md)
  — accepted decision record: this is a single-owner application, not
  multi-tenant.
- [WINE-RECORD-SPEC.md](WINE-RECORD-SPEC.md) — canonical wine record
  (`wine_ref` + owner facts) design. The Parent-SKU wine card, CellarTracker
  search, owner release anchors and saved scenarios are implemented;
  source-neutral `wine_locals` identity remains deferred.
- [HISTORIC-REFERENCE-PRICE-DESIGN-REVIEW-2026-10-02.md](HISTORIC-REFERENCE-PRICE-DESIGN-REVIEW-2026-10-02.md):
  proposed owner-only reference per 75 cl bottle across BBR, offers, manual
  entries and CellarTracker, with a live conflict profile and source rules.
- [HISTORIC-REFERENCE-PRICE-IMPLEMENTATION-PLAN-2026-10-02.md](HISTORIC-REFERENCE-PRICE-IMPLEMENTATION-PLAN-2026-10-02.md):
  migration, app cutover and release checks for the historic reference price.
- [FAVOURITES-SPEC.md](FAVOURITES-SPEC.md) — favourites functional spec.
  Marked "built and pushed" with the landing commits listed.
- [IMPORT-SOURCE-PROFILES.md](IMPORT-SOURCE-PROFILES.md) — observed CSV
  contracts for the BBR and CellarTracker import sources (source files
  themselves are private and stay outside git).
- [BBR-HOLDINGS-HISTORY-EPIC.md](BBR-HOLDINGS-HISTORY-EPIC.md): epic and user
  stories for the BBR history feature implemented through its Slice 8
  close-out on 5 September 2026.
- [BBR-HOLDINGS-HISTORY-FUNCTIONAL-SPEC.md](BBR-HOLDINGS-HISTORY-FUNCTIONAL-SPEC.md)
  — agreed product behaviour for effective dates, current authority,
  consolidated positions and reported purchase-price history. §4.5 (duplicate
  files) was amended 5 September 2026; the superseded rule is kept in place.
- [BBR-HOLDINGS-HISTORY-ENGINEERING-VIEW.md](BBR-HOLDINGS-HISTORY-ENGINEERING-VIEW.md)
  — initial engineering constraints and technical-design questions; not a
  schema or implementation plan.
- [BBR-HOLDINGS-HISTORY-IMPLEMENTATION-PLAN.md](BBR-HOLDINGS-HISTORY-IMPLEMENTATION-PLAN.md)
  provides the storage shape, decisions and implementation record. Slices 0
  to 8 are on `main`; Slices 9 and 10 are deferred and Slice 11 was removed at
  close-out.
- [BBR-HOLDINGS-HISTORY-IMPLEMENTATION-PLAN-REVIEW.md](BBR-HOLDINGS-HISTORY-IMPLEMENTATION-PLAN-REVIEW.md)
  — first external review of the plan (3 September 2026): four correctness and
  deployment blockers. Answered point by point in §8 of the plan.
- [BBR-HOLDINGS-HISTORY-IMPLEMENTATION-PLAN-SECOND-REVIEW.md](BBR-HOLDINGS-HISTORY-IMPLEMENTATION-PLAN-SECOND-REVIEW.md)
  is the second release-gate review (5 September 2026). It records the remaining
  data-integrity blockers, recommended product decisions and strict limits on
  production verification workloads. Answered in §9 of the plan.
- [RELEASE-OFFER-INGESTION-SKILL.md](RELEASE-OFFER-INGESTION-SKILL.md) —
  draft spec for the skill that screens incoming BBR offer emails and stages
  release prices into the existing Gmail ingestion path. Scoped to releases,
  not back vintages; no code yet.
- [RELEASE-OFFER-INGESTION-TEST-RUN-2026-09-03.md](RELEASE-OFFER-INGESTION-TEST-RUN-2026-09-03.md) —
  first supervised run: triage and classification over 3 months of mail, no
  extraction or writes.
- [RELEASE-OFFER-INGESTION-TEST-RUN-2-2026-09-03.md](RELEASE-OFFER-INGESTION-TEST-RUN-2-2026-09-03.md) —
  second supervised run: a month's batch extracted to the full row contract
  and reviewed, still no writes. Surfaces a volume question (two bulk
  back-vintage list emails are 113 of the batch's 150 rows) and one
  self-contradictory price that needs a human call before staging.
- [CELLARTRACKER-IMPLEMENTATION.md](CELLARTRACKER-IMPLEMENTATION.md) —
  CellarTracker import, matching and comparison. Explicitly says its
  deployment statements are dated observations to be checked against the
  live migration ledger before release.
- [MATCHING-FUNCTIONAL-SPEC.md](MATCHING-FUNCTIONAL-SPEC.md) — Part A:
  consolidating the two matching pages into one `/matches` surface.
  Complete on `main` as of 1 September 2026, including the shared components,
  redirects and relabel sweep.
- [MATCHING-RECONCILIATION-SPEC.md](MATCHING-RECONCILIATION-SPEC.md) —
  Part B: reacting when a wine gets a live ask (release-offer buy-side only).
  Design paper; two decisions (scope, latency target) gate the schema.
- [MATCHING-FUNCTIONAL-SPEC-REVIEW.md](MATCHING-FUNCTIONAL-SPEC-REVIEW.md) —
  first external adversarial review of the original single paper
  (30 Aug 2026); the split into Parts A and B is its main recommendation.
- [MATCHING-SPECS-SECOND-REVIEW.md](MATCHING-SPECS-SECOND-REVIEW.md) —
  second review, of the split docs (31 Aug 2026): Part A needs a contract
  cleanup, Part B needs its two decisions closed.
- [MATCHING-QUEUE-TRIAGE-SPEC.md](MATCHING-QUEUE-TRIAGE-SPEC.md) —
  cutting the `/matches` queue down to the work that is real
  (3 Sep 2026): coverage tiering and a symmetric second-wine conflict
  flag. Measured against live data; it reverses two decisions the original
  proposal made. Slices 1 and 2 applied to production on 3 Sep 2026; slice 3
  (a more accurate coverage metric) was applied and reverted the same day on
  performance — see §8. Confirm state against the ledger, not this line.
- [MATCHING-QUALITY-AND-REVIEW-PRIORITISATION-PLAN.md](MATCHING-QUALITY-AND-REVIEW-PRIORITISATION-PLAN.md):
  proposed 6 September 2026 epic and implementation plan to remove the
  default coverage gate, add versioned field-aware matching evidence, and
  prioritise every unresolved group without widening automatic linking.
- [MATCHING-QUALITY-EVALUATION-2026-09-06.md](MATCHING-QUALITY-EVALUATION-2026-09-06.md):
  read-only production baseline, challenge-set decisions, local verification
  and the held-out and performance gates that still require a data branch.

## Roadmap

- [ROADMAP-2026-07.md](ROADMAP-2026-07.md) — product roadmap revised 31 July
  2026. It retains the product rationale but is no longer the current delivery
  sequence. A new short roadmap waits on the next product-priority decision.

## Phase implementation history

A historical build log, phase by phase. Useful for *why* something is shaped
the way it is; not a reliable source for *whether* it shipped as described —
several predate the 20 August and 27 August review/incident docs below,
which found and corrected real drift between what phase docs claimed and
what the deployed code did.

- [PHASE1.md](PHASE1.md) — persistent scan store, plain-language explainer.
- [PHASE1A-entity-model.md](PHASE1A-entity-model.md) — entity model & API
  validation.
- [PHASE2-catalogue-browser.md](PHASE2-catalogue-browser.md) — catalogue
  browser plan, confirmed implemented (status line verified against current
  code 27 August 2026; saved queries shipped as the larger server-side
  "Saved Scenarios" feature rather than the browser-local version planned
  here).
- [PHASE3-4-IMPLEMENTATION.md](PHASE3-4-IMPLEMENTATION.md) — persistent
  catalogue and scanner.
- [PHASE5-IMPLEMENTATION.md](PHASE5-IMPLEMENTATION.md) — cellar holdings and
  history (BBR + CellarTracker).
- [PHASE7-IMPLEMENTATION.md](PHASE7-IMPLEMENTATION.md) — BBR release prices.

## Reviews and incident reports

Point-in-time snapshots. Read the date; do not assume a finding is still
open or still fixed without checking.

- [CODEBASE-REVIEW-2026-07-31.md](CODEBASE-REVIEW-2026-07-31.md) — defects
  and maintenance order as of 31 July 2026. See
  [CODEBASE-REVIEW-2026-07-31-RESPONSE.md](CODEBASE-REVIEW-2026-07-31-RESPONSE.md)
  for the 27 August 2026 check against current code: 2 of 14 items fixed, 12
  still open at that date. This is not the current backlog count.
- [INDEPENDENT-REVIEW-2026-08-20.md](INDEPENDENT-REVIEW-2026-08-20.md),
  [PERFORMANCE-REVIEW-2026-08-20.md](PERFORMANCE-REVIEW-2026-08-20.md),
  [REPOSITORY-HEALTH-2026-08-20.md](REPOSITORY-HEALTH-2026-08-20.md) — three
  independent reviews commissioned 20 August 2026 (implementation
  correctness, response-time, and repository health respectively).
- [REVIEW-RESPONSE-2026-08-20.md](REVIEW-RESPONSE-2026-08-20.md) — the
  project's response to the three reviews above: what was accepted, what was
  disputed, and the resulting work plan at that date. Several actions later
  shipped; this is not the current backlog.
- [DEPLOYMENT-INCIDENT-2026-08-27.md](DEPLOYMENT-INCIDENT-2026-08-27.md) —
  the catalogue-read-model deployment incident: root causes and the rules
  adopted from it (also folded into [`../AGENTS.md`](../AGENTS.md)).
- [DEPLOYMENT-INCIDENT-2026-08-28.md](DEPLOYMENT-INCIDENT-2026-08-28.md) —
  the next-day production outage that followed from it: the 27 August restart
  was not a recovery, the instance stayed degraded overnight, and around the
  ~03:00 UTC nightly backup it became fully unreachable for ~13 hours. The
  causal mechanism (disk-I/O starvation) is a documented working hypothesis,
  not a confirmed root cause; the timeline and ruled-out causes are
  established. Rules also folded into [`../AGENTS.md`](../AGENTS.md).
- [STORAGE-RETENTION-PLAN-2026-10-01.md](STORAGE-RETENTION-PLAN-2026-10-01.md)
  — proposed 1 October 2026 after two failed daily sweeps: the database is at
  the free-tier 500 MB limit and its working set no longer fits in memory.
  Plan (revised after review the same day): proven offline backup, drop
  unused indexes, batched 30-day retention on `observation_events`, then
  resume the (currently disabled) sweep.
- [SWEEP-WRITE-REDUCTION-2026-10-02.md](SWEEP-WRITE-REDUCTION-2026-10-02.md)
  — proposed 2 October 2026 after the instance degraded again overnight on
  the free plan (Nano, 0.5 GB). Make the sweep write only changed rows
  instead of rewriting the whole ~52k-wine book daily, reset query
  statistics after each run, and drop "Last seen" from the catalogue.
- [REST-CHECK-DECOUPLING-2026-10-02.md](REST-CHECK-DECOUPLING-2026-10-02.md)
  — design, 2 October 2026: move the per-run REST-check timestamp into a
  narrow table served through `catalogue_view`, so it stops forcing ~45k
  cached-view row rewrites per sweep, without rebuilding the 17 views on
  the cached views.
- [ARBITRAGE-SCHEDULER-EVENTBRIDGE.md](ARBITRAGE-SCHEDULER-EVENTBRIDGE.md)
  — 11 October 2026, deployed the same day: hourly EventBridge trigger for
  the arbitrage scanner (GitHub's cron fires ~3 of 16 runs a day, hours
  late), plus the 23:00-08:00 UK quiet-hours guard. Extended 10 December
  2026 with a nightly 21:30 UTC trigger for the sweep, which now runs every
  night; the stack update is pending.
