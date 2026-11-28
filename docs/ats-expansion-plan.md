# ATS expansion plan

Status: proposed, 2026-11-28. Scope: raise the number of internship postings the
worker can submit to without you, while keeping the worker contract intact. That
means opaque action IDs, journaled writes, never retrying an unknown outcome, and
a verified native acknowledgement before an ATS joins the restricted rollout.

## Where the postings are

These are internship postings in the ledger that are not already excluded as
senior, full-time or the wrong role (2026-11-28):

| ATS | Internship postings | Current state |
|---|---:|---|
| Workday | 2,375 | UI flow, accounts and Gmail activation exist. No verified submission yet. The API is rate-limiting this IP. |
| Lever | 775 | Adapter exists. hCaptcha on almost every submit (0 of 22 got through without a human). |
| SmartRecruiters | 141 | Discovery only |
| Workable | 80 | Discovery only |
| Microsoft, AMD, Apple, Amazon portals | ~190 | Discovery only. Each needs a signed-in candidate account. |
| iCIMS | 31 | Posting read adapter only |

Workday and Lever together hold about 3,150 postings. The three new adapters
together cover about 250. The order below follows that.

## Phase 1: Workday (largest gain, mostly built)

1. Let the throttle lift. The discovery sweep is now paced, stops on the first
   429 and backs off 6–48 h (`discovery.sweep_portals`).
2. Make posting reads throttle-aware. When `portals:workday` is backing off,
   screening defers Workday postings as `rate_limited` instead of marking them
   `posting_fetch_failed` / `posting_changed_review`. Retry once the backoff
   clears; never during it.
3. Re-run one controlled submission (`rollout controlled`, then
   `run --no-discovery --job-id …`) on a posting whose title matches the official
   record. It must produce `verified_ui_application_readback`.
4. Recommission `restricted` with `workday`.

Exit: one verified Workday receipt, and Workday postings flowing in normal cycles.

## Phase 2: Lever (second largest)

hCaptcha is the blocker, and the worker will not solve or evade it. Options that
stay inside the contract:

- Batch Lever into a human-present window. The dashboard queues Lever postings
  that are ready to submit, you start the window, and each CAPTCHA is handed off
  with the existing sound alert. The worker fills and verifies; you only solve
  the challenge.
- Prefer Lever postings that offer an alternate apply route on the employer's own
  site or another ATS. `platform_routing` already resolves these.

Exit: Lever confirmations arrive during the window, with unknown outcomes held
per posting.

## Phase 3: new adapters (SmartRecruiters, then Workable, then iCIMS)

Each adapter follows the same pattern as Ashby/Greenhouse and ships on its own:

1. **Posting read**: the public JSON API (SmartRecruiters `/v1/companies/{id}/postings/{uuid}`,
   Workable `/api/v3/accounts/{slug}/jobs/{shortcode}`). It verifies requisition
   identity and the title, like `GreenhouseAdapter`.
2. **Form schema**: read the employer's own application form definition, then map
   it to the shared field model (`label`, `type`, `options`, `required`) so
   `answers.resolve` and the page planner work unchanged.
3. **Native submit**: one journaled request through the employer's own endpoint,
   with a request hash recorded before dispatch and the response hash recorded as
   `native_ats_acknowledgement`. Unknown responses stay unknown.
4. **Synthetic fixtures**: a local fixture server for each ATS. It covers
   success, validation errors, CAPTCHA, duplicate application and timeout.
   No side-effectful test hits a real employer.
5. **Controlled live run**: one posting, then a restricted recommission with the
   new ATS.

Estimate: about 1–2 sessions per adapter for steps 1–4, plus one supervised
controlled run each. iCIMS is last: it is login-gated per tenant and has the
fewest postings.

## Phase 4: big-tech portals (optional)

Microsoft (Eightfold), Apple, Amazon and AMD each need a candidate account and
have custom multi-step flows. Treat them like Workday: a per-tenant account from
the vault, Gmail verification, and a UI flow with readback. Do this only after
phases 1–3, because each portal is a separate adapter with a single employer
behind it.

## Throughput settings (separate from coverage)

- Per cycle: 10 (restricted ceiling `MAX_CYCLE=10`).
- Per day: 20 (restricted ceiling `MAX_DAILY=20` in `hireme/rollout.py`). At 10 per
  cycle, the daily cap is reached after two cycles. Raising it means changing
  the restricted-stage ceiling in code, which is a policy decision.
- Same role under several location listings counts as one application
  (`duplicate_role`).
