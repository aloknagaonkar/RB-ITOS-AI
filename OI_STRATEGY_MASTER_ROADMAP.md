# OI Strategy Master Roadmap

**Project:** RB-ITOS-AI — NIFTY Three-Strike OI Analysis  
**Version:** 2.9 | **Baseline date:** 2027-01-01 (IST)  
**Scope:** Research, observation and shadow modeling only. This document does not authorize broker orders, live execution, or modification of existing strategy rules.

## 1. Objective and boundaries

Consolidate the OI research into two reversal patterns and two continuation patterns. Establish the wall and its approach direction before attributing a trade. Keep HILEGA E08 independent of the OI strategies. Preserve original Row E, Row F and Row F BE30 as reference models; keep FEC and CEC independent until new variants are qualified. Never overwrite historical ledgers or infer trades from an unconfirmed snapshot.

Research promotions: **Research → Backtested → Qualified → Shadow deployed → Forward validated**. A successful deployment or unit test is not proof of historical profitability or forward validity. Status below reflects the project discussion and reported deployment/research output as of the baseline date, not a fresh VM audit.

## 2. Priority and dependency order

| Priority | Workstream | Deliverable | Status |
|---|---|---|---|
| P0 | DATA-01, DATA-02 | Three-strike PCR vs ladder PCR; independent moving Cricket/OI basket hysteresis | COMB-01 retrospective comparison complete; ladder/PCR candidates for forward research |
| P0 | WALL-01–04 | Fixed-wall lifecycle and moving-basket FCW-D15/D20 qualification | Basket comparison complete; strict fixed-hold gate underperformed; structural lifecycle research remains open |
| P0 | COMB-01 | Basket hysteresis × PCR ratio × fixed-wall confirmation | 72-model / 50-session VM replay complete; forward qualification pending |
| P0 | DATA-03 | Candle/PCR consumption reliability | Partial fix deployed; root cause validation open |
| P1 | PAT-03, PAT-04 | Farsh Toota / Chhat Toota, including retest | Research |
| P1 | PAT-01, PAT-02 | Genuine Farsh Bounce / Chhat Rejection | Research; baseline rows deployed |
| P1 | SIG-01–06 | OI flow, quadrants, distance, technical dependency, G-series | Research |
| P1 | EXIT-01–04 | Independent exit comparisons | Partial shadow deployment |
| P2 | MP-001–005 | Market-session recognition, separate from entry rules | MP-001 shadow deployed; forward validation pending; other patterns proposed |
| P2 | VAL-01–05 | Unseen sessions, costs, portfolio, forward validation | Pending / ongoing |
| Ongoing | OPS-01–05 | Data, audit and recovery readiness; independent E08 | Ongoing |

P0 data and wall work can proceed in parallel; combine only after individual comparators are reproducible. Keep observation-only safety throughout.

## 3. Data foundation

| ID | Improvement | Status / next evidence |
|---|---|---|
| DATA-01 | Three-strike PCR vs existing spot-centred ladder PCR | Compare on the same selected basket and causal decision boundary. Separately vary basket movement; preserve locked display semantics until reviewed. |
| DATA-02 | Moving 100-point three-strike basket hysteresis | All six historical basket variants replicated and extended to BE30 in COMB-01. FCW_D15_2 with existing ladder PCR leads all three rows after illustrative 2-point costs; forward comparison pending. No live changes. |
| DATA-03 | Candle/PCR confirmation consumption | 45→60 s window, 2 s pending polling, 10 s normal polling and timing telemetry were deployed. Verify same-slot retry consumption, actual worker evaluation and commit timestamps, not just pair arrival. |
| DATA-04 | Freshness, missing data, exact evidence | Fail closed on stale/missing candle, quote, strike, expiry or OI; missing is not zero. Keep exchange time, receipt, persistence and evaluation timestamps distinct. |
| DATA-05 | Fixed-strike vs moving-basket OI | Attribute flow only over comparable strikes and expiry; do not confuse basket membership changes with OI changes. |

**Open DATA-03 incident:** The original investigation identified 23 missed confirmations on 29 December. On 29 December at 15:03 IST, the first observed candle/PCR pair was ready around 36.76 s after the boundary but the worker expired its 60 s window (14 attempts); processing/commit evidence was insufficient to prove the cause. At 15:06 a body was verified (12 attempts). Increasing the window alone is not proof of resolution. Correlate all misses with arrival, read, retry, decision and commit.

## 4. Wall intelligence

| ID | Improvement | Status / next evidence |
|---|---|---|
| WALL-01 | Fixed-wall lifecycle | Historical research; maintain immutable wall identity (strike, expiry, establishment timestamp and side), independent of current dynamic wall selection. |
| WALL-02 | FCW_D15_2 | Moving basket with 15-point overshoot and two consecutive verified 3m closes; original ladder PCR unchanged. Strong historical candidate, no deployed entry-rule change. |
| WALL-03 | FCW_D20_2 | Moving basket with 20-point overshoot and two consecutive verified 3m closes; original ladder PCR unchanged. Compare independently with D15 and baseline. |
| WALL-04 | Approach direction, wall persistence and strength | Verify actual historical approach from above/below, OI persistence at the same contracts, first test/retest and role transition. A price merely rising to a strike does not establish a Farsh Bounce. Distinguish fresh, tested, broken, retested, flipped and invalidated walls. |

A broken Chhat can become Farsh only after evidence of acceptance/retest from above; a broken Farsh can become Chhat only after evidence from below. Keep uncertain transitions explicitly unclassified. The legacy dynamic wall label is not a substitute for the original entry wall.

**Reported research reference (50 sessions; not independently rerun for this document):** FCW candidates were reported to improve modeled BASE_E from INR 7,884.50 to INR 33,933.25 (about +330%) and BASE_F from INR 3,900 to INR 23,728.25 (about +508%). Reported maximum drawdown declined from INR 9,548.50 to INR 7,146.75 / 7,185.75. These are user-reported aggregate modeled results, not live returns; confirm exact per-variant attribution, costs, sample and drawdown definitions against the source report. Do not assume dynamic PCR and FCW improvements add together.

### COMB-01: controlled comparator matrix (corrected 2026-12-31)

Source review of the exact FCW implementation establishes that FCW_D15_2/D20_2 are moving **Cricket/net-OI basket** policies, not fixed-wall entry filters. Existing PCR is total put OI / total call OI over the available spot-centred ±500 point ladder, independent of the three-strike basket. Existing D15_2 E/F modeled gross net was INR 33,933.25 / 23,728.25 with closed-trade DD INR 7,146.75 / 7,185.75. D20_2 E/F modeled gross net was INR 29,142.75 / 20,026.50 with DD INR 7,146.75 / 9,561.50. The prior 7,185.75 figure is D15_2 Row F, not D20_2 Row F. These are historical sampled results before costs, not a combined PCR/wall improvement or actual return.

| Independent factor | Configurations |
|---|---|
| Cricket/net-OI basket | FCW_L, FCW_D0, FCW_D15_1, FCW_D15_2, FCW_D20_1, FCW_D20_2 (original exact basket transition and same-basket anchor replay) |
| PCR input | LADDER (existing), THREE_STRIKE (new hypothesis: selected put OI / selected call OI, unchanged 0.90/1.15 gates, missing not zero) |
| Wall gate | NONE (original); FIXED_HOLD_10L_9M (same expiry, same strike, same contracts, at least 9 minutes prior established role, current qualifying leg OI ≥10 lakh, exact reference wall accepted lifecycle bounce/rejection or flipped hold from a verified 3m candle) |
| Native entry/exit policy | Row E, Row F, Row F BE30; unchanged runtime entry/exit, sampled observations |

6 × 2 × 2 × 3 = 72 independent modeled combinations, exactly the original 50 accepted dates from the FCW and role-retest reports. No new breakout admissions; fixed hold is an additional reversal gate, not a genuine reversal-only classification or replacement wall selector. Exact prior E/F pairs, basket shifts, eligibility, closed trade identities, open identities and aggregate totals must reconcile before interpreting new results. BE30 newly matched using the same unmodified runtime; original FCW report did not include BE30. Costs 0/1/2/4 option points per priced closed trade at modeled lot 65, no actual spread or broker fill claim. All retrospective cohorts, daily reports and paired factor contrasts, no untouched holdout. Future genuine reversals, breakout/retest research, unseen forward comparison and dynamic PCR shadow deployment remain separate tasks.

## 5. Four core market patterns

| ID | Pattern | Classification / research objective | Existing mapping |
|---|---|---|---|
| PAT-01 | Farsh Bounce (bullish reversal) | Established support approached from above; test and bullish rejection/hold. A mere upward crossing is not a bounce. | Row E/F/BE30 |
| PAT-02 | Chhat Rejection (bearish reversal) | Established resistance approached from below; test and bearish rejection. A mere downward crossing is not a rejection. | Row E/F/BE30 |
| PAT-03 | Farsh Toota (bearish continuation) | Established support breaks from above, with separate breakdown and retest variants. Early erosion is its own signal, not a confirmed break. | OIP-001 FEC (Pre-Farsh Toota) shadow deployed; confirmed break/retest research pending |
| PAT-04 | Chhat Toota (bullish continuation) | Established resistance breaks from below, with separate breakout and retest variants. Early erosion is its own signal, not a confirmed break. | OIP-002A CEC-T60 / CEC-TR40 (Pre-Chhat Toota) shadow deployed; confirmed break/retest research pending |

Research opening context, the original wall, price approach, candle body and close, wall-specific OI change, cricket, PCR and option quadrant separately. Record all gate results and reasons, not just first rejection. Do not promote a retest, reversal or breakout label without original wall and direction evidence.

Preserve OIP-001E / OIP-002E early experimental designations as research only unless separately qualified. Assess FEC/CEC against fixed-wall and dynamic-PCR candidates separately; compatibility is not established.

## 6. Signal optimization

| ID | Work | Research rule |
|---|---|---|
| SIG-01 | Cricket score | Keep current 1/4/6 scoring as the baseline; use comparable-basket change in difference. No silent redefinition. |
| SIG-02 | PCR directional thresholds | Baseline CE ≥0.90 and PE ≤1.15; retain until controlled comparisons support a change. |
| SIG-03 | Wall distance | Compare 20 / 30 / 40 / 50 points with a causal pattern filter; qualify reversal and continuation separately. |
| SIG-04 | ITM quadrant | Test Long Buildup, Short Buildup, Short Covering and Long Unwinding by pattern, side and selected contract. Current Row F uses qualifying traded-ITM Short Covering / Long Unwinding; opposing-wall quadrant is display context. Test PE Long Buildup on breakdowns independently. |
| SIG-05 | Directional OI flow vs cumulative net OI | Research consecutive directional OI changes, same-strike flow and cumulative sign as separate gates. |
| SIG-06 | Pure OI vs EMA/RSI-assisted variants | Compare without indicators vs predeclared EMA/RSI filters and consolidate G3/G4/G5 experimental and G6–G8 findings into core patterns. G8 forward observer was reported deployed; do not equate that with a qualified strategy. |

**29 December motivating evidence:** Cricket was bearish at 10:15 IST while cumulative net OI was +329.79 lakh; by 10:30 it was +23.18 lakh and at 10:33 it was −26.40 lakh. G4 rejected earlier boundaries on net OI confirmation. Test whether directional deterioration helps without hindsight or merely removing safeguards.

## 7. Entry and exit management

| ID | Baseline / experiment | Status |
|---|---|---|
| EXIT-01 | Row E/F original spot target, stop-loss and 15:15 session exit; entry window 09:30–14:00 IST | Preserve recorded baseline; compare FCW variants independently. |
| EXIT-02 | Row F BE30: arm after 30 favorable spot points, then breakeven on return | Existing shadow; separate FCW-D15/D20 and combined variants. |
| EXIT-03 | FEC 40/20 trailing exit; CEC-T60 fixed 60-point target and CEC-TR40 trailing variant | Existing shadow variants; verify exact exit contract against pinned code. |
| EXIT-04 | Fixed targets vs trailing vs breakeven; optional trailing target experiment | Research; same modeled entry and causal quote path, no assumed fill. Keep single-entry per independent model; do not add scale-out or daily SL cap silently. |

Entry audit must show strategy, pattern, direction, original wall/strike, expiry, selected ITM contract, candle/quote evidence, actual observation and decision timestamps, and gate results. Exit audit must show original stop/target, trail state, peak favorable/adverse excursion, exit reason/time/price and pricing availability. Distinguish NIFTY spot points from option-premium points and INR. Unpriced trades are unresolved, not zero P&L.

## 8. Session-pattern recognition (independent context)

| Code | Name | Status |
|---|---|---|
| MP-001 | Bull Trap → Farsh Erosion Cascade | V2D PURE_OI historical replay qualified; independent headless shadow and dedicated UI deployed on 8123; unseen-session forward validation pending. |
| MP-002 | Bear Trap → Chhat Erosion Cascade | Proposed, validate independently rather than mechanically mirroring MP-001. |
| MP-003 | Sustained bearish trend | Proposed research designation. |
| MP-004 | Sustained bullish trend | Proposed research designation. |
| MP-005 | Range-bound / choppy session | Proposed research designation. |

MP-001 stages: scanning → bullish expansion → bull trap → bearish transition → cascade forming → cascade confirmed → exhaustion. Classify using only information available at the decision time, with explicit gap/expiry invalidation. Retrospective session shapes are descriptive labels, not live trading signals. Compare cohorts and the original four patterns before any use as an entry filter.

MP-001 research release: [b0a8e630289cb51a4230a4edf7beb4fe73e9867a](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/b0a8e630289cb51a4230a4edf7beb4fe73e9867a).

### MP-001 ACK re-arm experiment (2026-12-30)

**Status: Backtested (exploratory), not qualified for forward/UI promotion.** The original ACK heredoc is preserved in [research/oi-mp001-ack-rearm-v1](https://github.com/aloknagaonkar/RB-ITOS-AI/tree/research/oi-mp001-ack-rearm-v1), commit [f999b1e8](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/f999b1e8ac696cc237e05aa83f8574ef97a41c82). Seven synthetic policy tests passed. This is a distinct implementation from the earlier 50-session MP-001 engine (ACK5 is a red breakdown retest, not a third-wall break). The five variants hold the supplied ACK rules fixed and change only re-arm policy and the new-attempt cutoff.

VM replay output dated 2026-12-30, 57 historical sessions through 2026-12-29 with at least 80 reconstructed bars; 2026-12-30 evaluated separately. Stage counts represent sessions reaching that stage. Medians represent remaining spot movement from the first occurrence of the stage to the subsequent session low; average invalidations are conditional on sessions reaching the given stage and can include later invalidations. Not realized P&L.

| Variant | S4 count | S4 median pts | S4 avg invalidations | S5 count | S5 median pts | S5 avg invalidations | S5 attempts A1/A2/A3+ |
|---|---:|---:|---:|---:|---:|---:|---|
| V1 one-shot | 20 | 102.53 | 0.40 | 20 | 96.55 | 0.40 | 20/0/0 |
| V2-A unlimited | 36 | 63.30 | 1.61 | 32 | 59.92 | 1.34 | 20/9/3 |
| V2-B max 2 | 30 | 63.30 | 1.00 | 29 | 61.45 | 0.97 | 20/9/0 |
| V2-C cutoff 13:30 | 33 | 69.20 | 1.21 | 30 | 60.23 | 1.00 | 20/9/1 |
| V2-D max 2 + cutoff 13:30 | 30 | 63.30 | 0.90 | 29 | 61.45 | 0.86 | 20/9/0 |

All variants reproduced 29 December Stage 5 (144.55 points remaining, no invalidation; included in historical sample). V1 stopped at Stage 2 on 30 December; all four re-arm variants reached Stage 5 (357.75 points remaining, one invalidation). 30 December is a discovery/regression case, not an untouched holdout.

**Candidate for further qualification:** V2-D retains 29/32 of the unlimited Stage 5 session count (+45% vs baseline) with lower conditional invalidations, but misses three Stage 5 detections requiring a third or later attempt. V2-C retains 30/32 and has the strongest Stage 4 median among re-arm variants. V2-D's Stage 5 median remains below the original baseline. Inspect paired sessions and lost opportunities before selecting a policy.

**Blocking data-quality finding:** panel_pcr non-null rows = 0. The original ACK1 condition bypasses PCR when missing, so this is effectively a price/OI-only replay, not evidence of PCR- or Cricket-confirmed performance. The original script also uses reconstructed sampled bars, an at-least-80-bar session gate, provider timestamps without proof of decision-time availability, persistence that can survive gaps, missing OI mapped to zero, and subsequent session low even after invalidation. Do not promote based on this run. Preserve the exact baseline; qualify causal PCR/quote joins with expiry and strike identity, full-session coverage and gap handling, verified timestamp availability, and invalidation-truncated excursion separately. Retest on the same comparable cohort and then unseen sessions. No live strategy changes.

### MP-001 verified-input PCR/Cricket comparison (2026-12-30)

**Status: Backtested (retrospective), not forward validated.** Verified-input research release [27f565a9](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/27f565a9c5507de5b868768fc310b763f026f0d7); 9 new and 19 existing tests passed on VM. Original raw ACK replay remains unchanged. The strict comparison uses verified candle close, causal quote pairs, fixed-contract match checks, gap/identity reset and sampled excursions before invalidation; it is not a like-for-like comparison with the raw 57-session median-to-session-low results.

50 sessions processed, 6,170/6,250 verified boundaries (98.72%), reconstructed PCR on all 6,170 accepted boundaries. Cricket direction hits on 2,251 and comparable four-boundary erosion on 3,266. Discovery days 29/30 December are separated from 48 retrospective historical sessions.

| Policy / confirmation | Stage 4 sessions (48) | Stage 5 sessions (48) | Stage 5 median sampled MFE pts | Stage 5 median sampled MAE pts |
|---|---:|---:|---:|---:|
| V2C pure OI | 28 | 24 | 49.17 | 47.72 |
| V2C PCR | 12 | 10 | 64.23 | 70.50 |
| V2C Cricket | 13 | 11 | 58.85 | 32.90 |
| V2C PCR + Cricket | 5 | 5 | 73.00 | 58.75 |
| V2D pure OI | 24 | 21 | 59.00 | 52.70 |
| V2D PCR | 12 | 10 | 64.23 | 70.50 |
| V2D Cricket | 13 | 11 | 58.85 | 32.90 |
| V2D PCR + Cricket | 5 | 5 | 73.00 | 58.75 |

All eight reached Stage 5 on 29 December; on 30 December pure OI and PCR reached Stage 5 with both policies, while Cricket and combined stopped at Stage 2. The pooled discovery Stage 5 median sampled MFE was 236.62 points for pure/PCR (2 sessions), versus 135.75 for Cricket/combined (1 session). Historical pure V2D gives up three Stage 5 sessions versus V2C (21 vs 24), with a larger conditional median MFE but also higher MAE. The fixed-basket Cricket experiment is selective and lower conditional MAE on the 11 reached sessions; it must not be used as a mandatory gate simply from this comparison. The combined gate has a small sample (5); PCR-only has higher median MAE than MFE. These are separate conditional medians, not a payoff ratio, win rate or P&L.

**Next:** inspect 30 December per-attempt gate timing and opening-basket direction after reclaim; test Cricket as context or at ACK3 only (predeclare rules, retain original 8 variants), paired lost/retained session outcomes, and unseen-day forward qualification. Keep V2D pure OI and V2C pure OI as primary coverage comparators and PCR/Cricket as independent context research. Do not promote to production or trade filter. Reconstructed PCR resolves missing field availability in this verified source, not proof of the exact original raw panel PCR; sampled quotes do not establish executable fills or full intrabar excursion.

### MP-001 strong-versus-weak discovery (2026-12-30)

**Status: historical session distribution recorded; forensic replay prepared, VM results pending.** V2-D Pure OI produced 23 Stage 5 sessions in the 50-session verified report, V2-C produced 26. First ACK5 per session, sampled MFE before observed invalidation: V2D had 1 extreme (>=250), 3 major (150–249), 3 strong (100–149), 6 moderate (50–99), 10 weak (<50); V2C had 1/3/3/7/12 respectively. All seven >=100-point detections were retained under the two-attempt cap. V2C-only detections on Oct 27 (73.00/46.90 MFE/MAE, A4), Nov 6 (16.65/48.55, A3), Dec 17 (0/31.80, A4). These categories are retrospective labels, not gates.

| Date | ACK5 IST | Attempt | Sampled MFE pts | Sampled MAE pts |
|---|---|---:|---:|---:|
| 2026-12-30 | 10:39 | 2 | 337.50 | 0.00 |
| 2026-11-23 | 11:21 | 1 | 242.45 | 28.95 |
| 2026-10-19 | 10:51 | 1 | 194.50 | 30.20 |
| 2026-11-11 | 12:48 | 2 | 179.75 | 27.40 |
| 2026-12-22 | 11:39 | 1 | 137.50 | 45.05 |
| 2026-12-29 | 11:27 | 1 | 135.75 | 1.35 |
| 2026-10-23 | 11:15 | 1 | 105.20 | 78.85 |

The 48-session retrospective cohort contains 5 strong, 6 moderate and 10 weak among 21 V2D detections; the two discovery days are both >=100. These counts do not prove an entry/exit edge.

| Task ID | Next work | Status |
|---|---|---|
| MP-001-FOR-01 | Replay exact frozen V2D Pure OI against prior verified report; compare every ACK5 session (7 strong including discovery, 6 moderate, 10 weak). Keep discovery dates separate. | Script published [c979ae8c](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/c979ae8c919c67aad4f29d6772c637a579a9bd5b); 6 forensic + 9 baseline qualification tests passed locally; VM replay pending |
| MP-001-FOR-02 | Compare ACK timing/duration, trap and second wall spacing, wall-specific 3/9m CE/PE OI and premium deltas/quadrants, selected ITM PE quadrant, fixed-strike erosion, same-ladder PCR slope, fixed-basket Cricket and candle rejection. Use only evidence available at each ACK; label outcomes retrospectively. | Included in forensic script; no threshold fitted |
| MP-001-GATE-01 | Compare no Cricket, early ACK1 only, late ACK3 only and both; retain previously reported PCR/Cricket variants and trace exact 30 Dec gate block. | Pending; separate controlled test |
| MP-001-FEC-01 | Compare FEC opportunities with contemporaneously available MP-001 context, account for entry time, overlap, and pricing. | Pending; do not merge independent strategies |
| MP-001-FWD-01 | Freeze any pattern fingerprint/quality rules before testing on future unseen sessions; include failure cases, coverage, costs and independent observation-only banner review. | Pending |

Forensic script recomputes and matches the original V2D run before feature extraction; a later journal append may only be accepted if the relevant coverage and replay remain identical. No change to existing detector, entries or exits; sampled MFE/MAE are not P&L. Preserve all prior P0 dynamic PCR, FCW and candle-consumption tasks, four core patterns, exit and operational roadmap items.

### MP-001 forensic results: ACK4 as candidate quality context (2026-12-30)

**Status: retrospective forensic replay completed; hypotheses pending controlled validation.** Release [c979ae8c](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/c979ae8c919c67aad4f29d6772c637a579a9bd5b), source pins and 15 VM tests passed, 23 V2-D first-ACK5 records reproduced. Historical cohort excluding 29/30 December: five strong (sampled MFE >=100), six moderate (50–99), ten weak (<50). No new gate has been deployed.

| Feature | Strong (5) | Moderate (6) | Weak (10) |
|---|---:|---:|---:|
| ACK4 bearish Cricket | 4/5 | 1/6 | 3/10 |
| ACK4 broken-wall PE OI falls (3m) | 4/5 | 2/6 | 7/10 |
| ACK4 bearish Cricket AND broken-wall PE OI falls | 3/5 | 0/6 | 2/10 |
| ACK4 median PE OI delta (lakh) | -6.4935 | +2.3387 | -0.9844 |
| ACK4 median CE OI delta (lakh) | +3.6894 | +0.6971 | +1.8171 |
| ACK4 median PCR | 0.8580 | 0.9810 | 0.9209 |
| ACK3 median 9m comparable net OI delta (lakh) | -41.0501 | -36.7022 | -40.1602 |
| ACK4 selected ITM PE short covering | 4/5 | 3/6 | 8/10 |
| ACK5 median sampled MFE (pts) | 179.75 | 81.90 | 2.775 |
| ACK5 median sampled MAE (pts) | 30.20 | 55.725 | 65.20 |
| Median subsequent quote samples | 76 | 52 | 14.5 |

ACK4 (second distinct Farsh breakdown) bearish Cricket appears more discriminating than ACK3 in this small discovery sample. Both 29 and 30 December had bearish Cricket and negative broken-wall PE OI change at ACK4. Exceptions: 23 November (242.45 sampled MFE) had PE OI rising at ACK4; 23 October (105.20) had no directional Cricket hit at ACK4. Do not mandate either single feature or conjunction from these five historical strong sessions. Short covering alone is not discriminating (80% of both strong and weak); ACK3 median net OI decline is very similar across strong/weak. At ACK4 comparable broad net OI flow exists for only 1/5 strong, 1/6 moderate and 0/10 weak; never treat unavailable as zero. The original ACK3 rule counts two declining intervals out of three and can have positive total 9m flow; test magnitude/sign separately if warranted. Much longer sampled follow-up in the strong cohort confounds excursion comparisons; use fixed horizons and explicit invalidation/censoring. Do not infer causality or trading expectancy from outcome-selected groups.

| Task ID | Status / next deliverable |
|---|---|
| MP-001-FOR-01 | Completed historical frozen forensic replay. |
| MP-001-FOR-02 | Initial feature discovery complete; inspect full paired per-stage reports and maintain predeclared features. |
| MP-001-GATE-01 | Pending ACK1-only, ACK3-only, ACK4-only and optional ACK5/context timing comparison; preserve no-gate baseline. |
| MP-001-GATE-02 | New: ACK4 matched-wall PE OI magnitude, CE OI addition, bearish Cricket singly and jointly; inspect lost strong cases before any filter. |
| MP-001-HORIZON-01 | New: compare fixed 15/30/60-minute sampled MFE/MAE and time-to-favorable/adverse thresholds, explicitly mark early invalidation, missing samples and session-close censoring. |
| MP-001-GATE-03 | New: ACK3 two-falls rule vs optional net-negative total; compare no gate, sign and magnitude; avoid tuning on five strong outcomes. |

Preserve MP-001-FEC-01 and MP-001-FWD-01 plus all earlier dynamic PCR, FCW, candle consumption, four core patterns, exit and operational work. No live promotion.

### MP-001 combined ACK quality qualification (2026-12-30)

**Status: published, 9 new + 9 qualified baseline + 6 forensic tests passed locally; VM replay pending.** Research release [cec41ec0](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/cec41ec0db968a371baa102c727f3fc830f39c8e). Run all three experiments and fixed horizons in a single read-only replay of the exact 50 verified sessions (48 retrospective, 29/30 December discovery separately), reproducing both V2D and V2C pure-OI runs and coverage before comparison. No detector or live strategy change.

| Task ID | Comparison | Status |
|---|---|---|
| MP-001-GATE-01 (ACK4 portion) | Existing fixed-opening-basket bearish Cricket at ACK4 vs no gate; preserve same-attempt ACK5 coverage and original strong sessions. | Code published; VM pending |
| MP-001-GATE-02 | Fixed broken-wall 3m PE OI decline (any, >=2L, >=5L, >=10L); CE OI addition (any, >=2L, >=5L); PE/CE and Cricket conjunctions. Missing values cannot pass the dependent filter. | Code published; VM pending |
| MP-001-GATE-03 (sign portion) | Original ACK3 two negative intervals out of three vs same rule AND strictly negative summed comparable 9m net OI. Replay full state machine, not post-hoc stage selection. | Code published; VM pending; magnitude thresholds remain separate |
| MP-001-HORIZON-01 | Fixed 15/30/60-minute sampled spot MFE/MAE, counts and time to sampled favorable/adverse 20/50-point excursions, explicit invalidation/gap/session-end censoring and complete-only comparison. | Code published; VM pending |

Two re-arm policies × two ACK3 rules × 12 ACK4 overlay configurations = 48 comparisons per cohort. ACK4 overlays describe whether a structural ACK4 event meets the context filter; they do not block or re-arm the structural state machine. ACK5 counts only when its own attempt passed ACK4. First qualifying ACK4 and ACK5 per session are counted independently; preserve all attempts and exact original first-ACK5 strong-case retention (>=100 sampled points before invalidation). Report both discovery days and historical sample separately. Fixed horizons start at recorded evidence availability, not nominal candle time. Outputs are sampled excursions, not hypothetical fills or P&L; 29/30 are not holdout days and thresholds are retrospective hypotheses.

**Outstanding, not superseded:** MP-001-GATE-01 ACK1-only/ACK3-only/both/ACK5 Cricket timing and context comparisons; MP-001-GATE-03 magnitude tests if justified; MP-001-FEC-01 contemporaneous FEC overlap; MP-001-FWD-01 unseen-session validation and observation-only banner. Preserve all dynamic PCR, fixed-wall lifecycle, four core patterns, candle confirmation, portfolio, costs, exits, HILEGA and operational tasks. Update this roadmap with paired VM evidence and lost strong cases before deciding on any promotion.

### MP-001 combined ACK quality results (2026-12-30)

**Status: retrospective VM replay complete, no live promotion.** Release cec41ec0db968a371baa102c727f3fc830f39c8e; report identifier nifty-mp001-ack-quality-20261230-173059. 24 regression tests passed, runtime pins passed, 50 sessions processed; READ_ONLY_MP001_ACK_QUALITY_COMPLETE observed. All 48 configurations per cohort reported. Verified frozen baseline replay for both policies. All 72 paired 30-minute printed aggregate comparisons across the three cohorts were identical between original ACK3 and net-negative ACK3. This does not establish identical event-level timelines or 15/60-minute results (not present in supplied stdout).

| V2D ACK4 context | ACK4 sessions (50) | ACK5 sessions (50) | Exact strong ACK5s retained (7) | Historical ACK4 30m complete MFE/MAE (n) | Historical ACK5 30m complete MFE/MAE (n) |
|---|---:|---:|---:|---|---|
| None | 26 | 23 | 7 | 27.35/26.10 (20) | 18.10/28.18 (18) |
| Bearish Cricket | 13 | 10 | 6 | 29.40/21.65 (9) | 18.60/28.95 (7) |
| PE OI fall | 18 | 15 | 6 | 7.35/31.25 (14) | 14.55/29.25 (11) |
| PE OI fall >=2L | 12 | 10 | 5 | 24.10/19.42 (8) | 28.65/30.20 (7) |
| PE OI fall >=5L | 9 | 7 | 4 | 24.10/19.42 (6) | 28.65/30.20 (5) |
| PE OI fall >=10L | 5 | 4 | 3 | 24.10/19.42 (2) | 18.90/15.10 (2) |
| CE OI rise | 23 | 20 | 7 | 27.30/25.85 (17) | 17.60/28.95 (15) |
| CE OI rise >=2L | 16 | 13 | 6 | 32.25/17.20 (11) | 28.65/28.95 (9) |
| CE OI rise >=5L | 9 | 6 | 3 | 24.10/19.42 (6) | 11.82/32.05 (4) |
| PE fall + CE rise | 17 | 14 | 6 | 9.10/29.30 (13) | 21.60/28.80 (10) |
| Cricket + PE fall (with or without CE rise) | 10 | 7 | 5 | 18.80/21.65 (7) | 14.55/27.40 (5) |

Historical medians exclude discovery dates 29/30 December. All-cohort strong retention refers to exact original first ACK5 with active-attempt sampled MFE >=100, not guaranteed profit or 30-minute success. V2C baseline 30 ACK4/26 ACK5 (all 50), 7/7 strong; any CE rise 27/23, 7/7; CE rise >=2L 18/14, 6/7. V2C historical 30m complete ACK4 MFE/MAE improves from 27.40/25.85 (23) to 34.30/9.45 (13) under >=2L CE addition, but ACK5 complete 30m MAE changes from 27.40 (19) to 27.75 (10). Conditional medians are not paired treatment effects.

- ACK3 net-negative sign: no incremental benefit in displayed aggregate comparisons; keep original rule frozen. Inspect exact per-event decisions and 15/60m summary before asserting complete equivalence. Magnitude tests remain separate.
- ACK4 any CE OI increase: only nontrivial tested overlay retaining all seven exact strong cases in both policies. Removes three ACK5 sessions per policy, but historical complete ACK5 median MFE decreases and MAE increases slightly in V2D. Retain as optional quality context, not mandatory gate.
- ACK4 >=2L CE addition: selective research candidate, improved 30m ACK4 conditional medians, but loses 11 November (179.75 MFE). Cricket loses 23 October (105.20); any PE fall loses 23 November (242.45); >=5L PE erosion also loses 30 December (337.50). Neither conjunction nor stricter magnitude qualifies as mandatory.
- Both discovery dates passed Cricket, any PE fall, >=2L PE fall, any CE rise and >=2L CE rise in both policies; >=5L PE fall/CE rise excluded 30 December. On those two days baseline pooled complete 30m ACK5 median MFE/MAE = 40.85/0.67 points; long-horizon moves are not captured by a 30m measure.
- Fixed horizon baseline historical V2D ACK5: 18 complete, 2 invalidated, 1 session/data end; 21 observed. Keep censored outcomes separate, compare same-event paired outcomes, and review 15/60-minute report and actual per-attempt weak-case retention before claiming quality improvement. No transaction costs/slippage, fills or causal trading edge demonstrated.

**Task disposition:** MP-001-GATE-01 ACK4 portion completed retrospectively, remaining early/late Cricket timing pending. MP-001-GATE-02 retrospective comparison completed; keep unfiltered detector plus optional CE-rise context for prospective validation; no mandatory threshold selected. MP-001-GATE-03 sign experiment completed at printed aggregate level; event-level check and optional magnitude tests pending. MP-001-HORIZON-01 30m analysis completed from stdout; 15/60m report review and paired timing/censor checks pending. MP-001-FEC-01 and MP-001-FWD-01 remain pending. Preserve all previously tracked priorities and independent strategy boundaries.

### MP-001 / FEC causal overlap and horizon review (2026-12-30)

**Status: research code published; VM replay pending.** [Release e6c57ba3](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/e6c57ba36edd61d0449043bc273ca0deb9f3c52c); 6 new overlap tests plus 24 existing MP-001 tests passed locally. No live rules changed.

| Task | Deliverable | Status |
|---|---|---|
| MP-001-HORIZON-01 | Print existing frozen 15/30/60-minute complete and censored statistics for baseline and key ACK4 contexts; retain full existing quality groups in report. | Runner ready; VM output pending |
| MP-001-GATE-03 | Reproduce both original and net-negative event/excursion streams against frozen qualified and quality reports; list event-level differences by policy/date. | Runner ready; VM output pending |
| MP-001-FEC-01 | Run existing independent FEC reconstruction on the exact 50 MP-001 qualified dates; compare prior active ACK1/2/3/4/5 and optional ACK4 CE-rise context at FEC quote-record time, with no changes to FEC admission or exit. | Runner ready; VM output pending |
| MP-001-FWD-01 | Freeze retrospective context hypotheses; qualify unseen sessions and assess lead times, false alarms, invalidations and sampled exit outcomes. | Pending; requires future session evidence |

Use the exact frozen quality report; revalidate source pins, coverage, baseline detector and both quality variants before overlap comparison. Count simultaneous ACK separately from a strictly earlier warning. Reset context after invalidation, require current expiry and fresh verified MP evidence, and compare active attempts only. Distinguish eligible FEC opportunities from independently admitted modeled entries, closed and unresolved trades. Report closed spot/option points, priced coverage, wins/losses, MFE/MAE and median lead time for context and non-context groups. Report dates with ACK4 but no FEC entry; do not use retrospective ACK5 outcomes to classify earlier FEC entries. Discovery 29/30 December separate from the remaining 48 sessions. The independent historical FEC reconstruction is not the actual live ledger; subgroup results are descriptive, not a counterfactual re-admission backtest, and do not include costs or slippage. All prior roadmap work stays active; no strategy/service changes or broker orders.

### MP-001 / FEC causal overlap results (2026-12-30)

**Status: retrospective VM validation complete, no live promotion.** Release e6c57ba36edd61d0449043bc273ca0deb9f3c52c, report identifier nifty-mp001-fec-overlap-20261230-174450. 30 regression tests, runtime pins and frozen replay checks passed; all 50 sessions processed; READ_ONLY_MP001_FEC_OVERLAP_COMPLETE observed.

FEC historical independent reconstruction across all 50 sessions: 56 eligible opportunities, 41 closed modeled trades, 26 spot wins / 15 losses, +793.40 spot points and +564.50 option premium points (41/41 priced); no unresolved. Discovery 29/30 Dec: 4/4 spot wins, +245.50 spot / +184.45 premium points. Remaining 48 sessions: 37 closed trades, 22 wins / 15 losses, +547.90 spot / +380.05 premium points. No costs/slippage; not actual live ledger.

| Prior active MP context | V2D historical (48) trades, wins/losses | V2D spot / premium points | V2C historical trades, wins/losses | V2C spot / premium points |
|---|---|---|---|---|
| None required (all FEC) | 37, 22/15 | +547.90 / +380.05 | 37, 22/15 | +547.90 / +380.05 |
| ACK1 | 19, 11/8 | +188.50 / +141.00 | 22, 14/8 | +412.00 / +292.25 |
| ACK2 | 13, 8/5 | +169.10 / +114.30 | 15, 10/5 | +360.75 / +242.50 |
| ACK3 | 9, 7/2 | +173.90 / +121.40 | 11, 9/2 | +365.55 / +249.60 |
| ACK4 | 5, 4/1 | +81.70 / +48.75 | 7, 6/1 | +273.35 / +176.95 |
| ACK5 | 4, 3/1 | +43.30 / +25.65 | 4, 3/1 | +43.30 / +25.65 |
| ACK4 + CE OI rise | 3, 2/1 | +29.90 / +20.25 | 5, 4/1 | +221.55 / +148.45 |

Nested overlapping cohorts, not additional trades. V2C prior ACK3 retains 11/37 historical trades (9 wins, 2 losses) and +249.60/380.05 premium points; complement 26 trades (13 wins, 13 losses) +130.45 premium points. Median elapsed time since ACK3 for matched admitted FEC entries: V2C 2162.59s (~36.04 min), V2D 3231.42s (~53.86 min). This is age of earlier active ACK, not predictive accuracy or guaranteed advance warning. All 50 V2C ACK3: 14 trades, 12 wins/2 losses, +379.55 premium points; V2C ACK4: 10 trades, 9/1, +306.90 premium. Both discovery sessions included 4 FEC wins; one entry occurred before ACK3/4/5 and at ACK2 availability, so mandatory context would lose it. No earlier ACK4-conditioned entry on 11 V2D ACK4 session dates lacking any FEC entry (13 V2C); absence of FEC is not evidence of a false alarm. Keep the original FEC unchanged; ACK3 context in V2C is a promising optional classification, not mandatory eligibility. Do not infer profit improvement from subsets of pre-existing closed entries; new admission simulation and prospective comparison would be required.

**Fixed horizon (48 historical, V2D Pure OI, complete windows):**

| Stage/context | 15m median MFE/MAE (n) | 30m median MFE/MAE (n) | 60m median MFE/MAE (n) |
|---|---|---|---|
| ACK4 base | 6.60/17.20 (23) | 27.35/26.10 (20) | 52.58/26.80 (16) |
| ACK5 base | 14.90/11.62 (20) | 18.10/28.18 (18) | 59.45/27.40 (13) |
| ACK4 CE rise | 6.10/20.35 (20) | 27.30/25.85 (17) | 56.05/26.35 (13) |
| ACK4 CE rise >=2L | 6.60/9.45 (13) | 32.25/17.20 (11) | 57.15/23.50 (9) |
| ACK5 CE rise >=2L at ACK4 | 16.90/11.62 (10) | 28.65/28.95 (9) | 66.52/29.58 (6) |

Longer windows have fewer survivors; 60m ACK5 base includes only 13/21 historical detections (8 censored); comparison is conditional, not proof of better holding time. Preserve observed and complete results plus censor reasons. ACK4 any CE rise still retains all seven strong historical+discovery reference cases, but not consistently improving medians.

**ACK3 event review correction:** While prior printed 30m aggregates matched, exact event/excursion streams differ under net-negative ACK3 on V2D 4 dates (Sep 28, Oct 27, Nov 5, Dec 7) and V2C 8 dates (Sep 28, Oct 13/27, Nov 5/26, Dec 4/7/17). Keep original rule; inspect specific ACK3 timings and causal gate-block reasons before any change. No equality claim at event level.

**Disposition:** MP-001-FEC-01 initial retrospective comparison complete; future counterfactual admission/paired overlap and unseen-session evaluation pending. MP-001-HORIZON-01 15/30/60 review complete for reported frozen contexts; censor/paired survival robustness pending. MP-001-GATE-03 exact comparison complete; changed-event attribution and optional magnitude test still pending. MP-001-GATE-01 other stage-specific Cricket tests remain pending. MP-001-FWD-01 freeze unfiltered V2D/V2C and optional prior ACK3 / ACK4 CE-rise classification for independent forward qualification; no mandatory gates, no changes to live FEC or other strategies. All prior roadmap priorities remain unchanged.

### MP-001-assisted early FEC admission research (2026-12-31)

**Status: code published, VM validation pending.** [Release 3346ba17](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/3346ba17def0c539f5cc74cf9c92b58b221f1d40); 11 new and 30 previous tests passed locally. Task MP-001-FEC-02: distinguish earlier independently modeled entries from previously measured FEC context-only subsets. Use the same exact 50 qualified dates, 48 historical excluding 29/30 December discovery. Require frozen MP detector/attempt context and original FEC overlap report to reproduce exactly per session before accepting results.

| Configuration | Prior MP context | Entry changes relative to existing FEC |
|---|---|---|
| FEC-BASE | None | Original FEC unchanged |
| FEC-MP-A | ACK3 | Retain bearish Cricket and ITM PE Short Covering; remove both prior-wall quadrant gates; require pre-wall prior-candle low break |
| FEC-MP-B | ACK3 | Same as A but no mandatory Cricket; retain directional negative latest matched-basket flow and ITM PE Short Covering |
| FEC-MP-C | ACK4 + CE OI rise | Fresh real wall or prior-candle low break; no mandatory Cricket; any measured ITM quadrant, not unavailable; no mandatory wall quadrant |
| FEC-MP-D | ACK5 | Fresh red candle below retested wall, bearish Cricket and ITM PE Short Covering; remove both prior-wall quadrant gates |

For all assisted variants: earlier (strictly prior, not simultaneous), current active MP attempt with valid expiry and fresh verified evidence; PCR PE threshold, negative latest fixed-basket flow, net known, verified red 3m body, live price below trigger within 20 spot points, valid ITM option contract and premium, original time window; unchanged stop reference +20 points and TRAIL40_20 / 15:15 cutoff. These explicit C/D rules are experimental, not existing FEC rules. Both V2D and V2C independently; each assisted-only and OR-BASE union, total 17 shadow configurations including baseline. Union does not guarantee all original entries are admitted: its earlier position can block a later baseline entry; baseline has priority if simultaneous eligibility. All positions independent, no broker execution.

Report modeled spot/premium net, win/loss counts, drawdown, MFE/MAE, stop losses, unresolved and pricing coverage, illustrative fixed 1/2/4 option-point cost scenarios. Compare first admitted position per session versus original baseline, lead seconds, spot difference and option price difference only for identical expiry/contract; not claim same trade or realizable savings. Exact-match closed count, additional-entry and missed-baseline sessions separately. Preserve day-level decisions and trade paths; review discovery dates separately and leave out-of-sample forward qualification pending. No modification of any live strategy, protected service or historical reference ledger. Do not promote based only on retrospective results.

**Tracking:** MP-001-FEC-01 context-only study completed; MP-001-FEC-02 admission experiment prepared and pending VM; MP-001-FWD-01 future unseen-session validation remains pending; original gate timing, ACK3 event attribution, all dynamic PCR/FCW/candle consumption, four patterns, CEC/FEC and HILEGA independent workstreams preserved.

### MP-001 assisted early FEC results (2026-12-31 IST)

**Status: 50-session VM replay complete; not forward qualified.** Release 3346ba17def0c539f5cc74cf9c92b58b221f1d40, report identifier nifty-mp001-fec-early-20261230-184100. Completion marker observed, all 50 daily reports plus summary present; frozen FEC baseline matches prior overlap. All 17 configurations evaluated, discovery 29/30 December separate. The following are sampled modeled option premium points, not INR or actual fills. Cost sensitivity 2 points per completed trade is illustrative.

| Model | All trades | All option points | All option DD | Historical trades (48 sessions) | Historical option points | Historical 2pt cost net |
|---|---:|---:|---:|---:|---:|---:|
| FEC-BASE | 41 | 564.50 | 111.10 | 37 | 380.05 | 306.05 |
| V2D-A | 18 | 391.75 | 27.40 | 14 | 206.05 | 178.05 |
| V2D-A-OR-BASE | 45 | 635.05 | 93.25 | 41 | 432.55 | 350.55 |
| V2D-B | 29 | 416.15 | 60.65 | 24 | 186.80 | 138.80 |
| V2D-B-OR-BASE | 56 | 659.45 | 153.40 | 51 | 413.30 | 311.30 |
| V2D-C | 35 | 210.85 | 95.50 | 29 | 32.55 | -25.45 |
| V2D-C-OR-BASE | 69 | 602.75 | 161.30 | 62 | 373.55 | 249.55 |
| V2D-D | 1 | 30.15 | 0 | 1 | 30.15 | 28.15 |
| V2D-D-OR-BASE | 41 | 579.15 | 111.10 | 37 | 394.70 | 320.70 |
| V2C-A | 21 | 501.95 | 27.40 | 17 | 316.25 | 282.25 |
| V2C-A-OR-BASE | 46 | 617.05 | 111.25 | 42 | 414.55 | 330.55 |
| V2C-B | 34 | 449.75 | 43.00 | 29 | 220.40 | 162.40 |
| V2C-B-OR-BASE | 59 | 564.85 | 171.40 | 54 | 318.70 | 210.70 |
| V2C-C | 42 | 326.55 | 108.90 | 36 | 148.25 | 76.25 |
| V2C-C-OR-BASE | 74 | 590.25 | 202.15 | 67 | 361.05 | 227.05 |
| V2C-D | 1 | 30.15 | 0 | 1 | 30.15 | 28.15 |
| V2C-D-OR-BASE | 41 | 579.15 | 111.10 | 37 | 394.70 | 320.70 |

V2D-A-OR-BASE strongest historical union by gross and 1/2/4 point sensitivity: 41 trades, 25 spot wins/16 losses, +432.55 premium vs +380.05 baseline (+52.50), DD 93.25 vs 111.10, spot DD 151.95 vs 172.85; 2pt cost +350.55 vs +306.05, 4pt cost +268.55 vs +232.05. All 50: 45 trades, 29/16 spot wins/losses, +635.05 premium, +883.50 spot; 6 assisted entries, 39 exact baseline closed matches, no missed baseline *sessions* (two baseline entries displaced). Earlier first entry only Dec 9 (~3.07min, +4.4 spot price difference, same contract premium 7.05 lower); no earlier first entry on 29/30 Dec. V2D-B-OR-BASE highest full-cohort gross but historical 2pt net only +5.25 over baseline, 4pt net below baseline (-22.75), with higher drawdown. Earlier first entry Dec 9 (~66.12min, same-contract premium 15.30 lower) and Dec 30 (~18.05min, 52.25 higher spot, different contract; no comparable premium saving). Full B union 56 trades, 33/23, +659.45 premium; 23 stop losses vs 15 baseline. V2C-A standalone has 17/21 all-cohort spot wins, DD 27.40, but misses 13 baseline sessions and lower total premium; selective comparison not replacement.

**Disposition:** MP-001-FEC-02 retrospective comparison completed. Freeze V2D-A-OR-BASE as primary independent forward research candidate, V2D-B-OR-BASE exploratory only, V2C-A selective comparator. No live promotion; repeat forward on unseen sessions. The earliest-entry benefit is rare (A one and B two earlier first-entry sessions), not the previous 36-minute median elapsed ACK3 context. Compare exact displaced entries and discovery-day timelines from per-day report, evaluate quote spread/cost/slippage and paired session outcomes; do not claim consistent earlier entry or actual profit. Preserve original FEC. Other pending tasks unchanged.

### Market Regime & Pattern Recognition Engine (MRPE) — agreed observation UI requirements (2026-12-31)

**Status: independent observation engine and dedicated 8123 UI deployed; first fresh-session validation and OI page integration pending.** Dedicated Market Regime & Pattern Monitor page plus compact read-only status above existing OI Live 3-Minute Market Commentary; unified monitor may display entry-time context. Existing FEC, CEC, Row E/F/BE30 and HILEGA rules and services unchanged. Register indefinitely many patterns under bearish, bullish, range-bound and transitional/uncertain regimes. Do not force regime from one pattern; allow concurrent active patterns and conflicting evidence. MP-001 is historically researched; proposed MP-002 and later IDs/names are not yet validated, no invented live steps. Dynamic registry supports versioned independent pattern-specific stage count, evidence, invalidation, re-arm, dependencies and validation status. Do not create duplicate shadow trades merely because several patterns qualify.

| Task ID | Deliverable | Status |
|---|---|---|
| MRPE-01 | Independent regime/state contract and dynamic pattern registry; uncertainty/conflict/staleness handling | Deployed for MP-001; multi-pattern actual conflict handling to validate with future registry additions |
| MRPE-02 | Reusable per-pattern timeline, green verified steps regardless of direction, amber evaluating, grey pending, red invalidated, blue rearmed; timestamp, evidence, wall, original attempt, audit and invalidations | Core timeline and scoped visual refinement deployed; per-pattern expanders published, VM qualification and fresh-session visual acceptance pending |
| MRPE-03 | Dedicated read-only Monitor page, active/failed/completed session timeline, pattern details and links; support multiple simultaneous bearish/bullish patterns | Dedicated 8123 page deployed and screenshot observed; actual multi-pattern session and replay acceptance pending |
| MRPE-04 | Shared read-only status API and compact context in existing OI page plus immutable entry-time attribution; no duplicate calculation or entry-rule changes | Status API deployed; OI page compact context and immutable attribution pending |
| MRPE-05 | Discover other bearish/bullish/range/transitional patterns from evidence, freeze and qualify separately; no fixed cap on registry | Pending: MP-002–005 are hypotheses, not deployed detectors |
| MRPE-06 | Forward qualification of MP-001 observation and assisted FEC in independent shadow state, no broker execution | Baseline and V2D-A-OR-BASE comparators deployed; unseen-session evaluation pending |

Keep roadmap priorities, all pending MP-001 gate/horizon/forward work, dynamic PCR/FCW, four wall patterns, portfolio and operational work. UI design is not a live deployment or strategy qualification.

## 9. Validation and promotion criteria

- **VAL-01 — Dataset:** use the reported 55 available full-day OI sessions (2026-09-28 through 2026-12-29) as a candidate pool, not automatic eligibility. The FCW research used 50 qualified sessions; preserve that exact comparable set and document exclusions, late starts, expiry changes, missing anchors and evidence gaps. Use verified underlying candle journals. Reconcile baseline ledgers first.
- **VAL-02 — Causality:** freeze model and parameters, separate development, discovery days and untouched validation sessions. No lookahead, reconstructed live fills, retrospective wall relabeling, or tuning against the final holdout. Record all attempted decisions.
- **VAL-03 — Costs and robustness:** model applicable fees, bid/ask spread, slippage and quote availability; compare multiple conservative assumptions. Report net/gross P&L, drawdown, MAE/MFE, win/loss counts and uncertain pricing. Report failure modes and results by date, expiry and market regime.
- **VAL-04 — Combined portfolio:** model overlapping exposure across E/F/BE30, FEC/CEC, qualified variants and HILEGA separately; do not sum mutually overlapping shadow P&L as realizable portfolio P&L. Test exposure/drawdown with explicit position and correlation constraints as research.
- **VAL-05 — Forward validation:** qualify multiple fresh sessions, including restart/gap cases and closed/unresolved decisions; verify original wall, signal, entry and exit against append-only evidence. Require approved thresholds and reproducible reports before advancing.

## 10. Operational reliability and safety

| ID | Item | Required verification |
|---|---|---|
| OPS-01 | Premarket warmup, authorization and current-session readiness | Reboot checks, timer/linger, source freshness and session-specific status; no false ready from yesterday's records. |
| OPS-02 | HILEGA E08 independent 20/20 audit | Preserve independent capture, native strategy boundaries, full-session vs forward-only coverage and observation-only flags. Do not change HILEGA with OI releases. |
| OPS-03 | Native source-version compatibility and journal continuity | Preserve cursor and journal identity; fail closed on version mismatch; verify no historical signal regeneration. Lifecycle reference package integrity mismatch remains a separate reconciliation task unless verified resolved. |
| OPS-04 | UI attribution and live telemetry | Distinguish snapshot/proposal, confirmed shadow entry, active, closed and stale; keep original wall and trade explanation; show last-known values as stale rather than inventing prices. |
| OPS-05 | Isolation and rollback | Source pins, immutable release, regression tests, backup and post-deploy health. No protected service restart, ledger mutation or broker execution as part of research. Any later approved deployment must explicitly document affected services. |

## 11. Tracking discipline

Every update must include task ID, exact configuration/version, status, code commit, replay report identifier (no credentials/private paths), sample/exclusions, quantitative results, safety checks, known limitations and next action. Do not mark a task Forward validated just because a deployment succeeds. Keep this document current as evidence arrives; do not replace historical reports or rename variants to mask changes.

Next action: extract paired trade-retention and full cost sensitivity from completed COMB-01, qualify frozen dynamic-basket/PCR candidates independently on unseen sessions, close the candle-consumption evidence gap, and then qualify the four core patterns. Keep MP-001 research independent and continue collecting forward observations without changing the baseline.

## Change log

### MRPE V1 standalone release (2026-12-31)

Published [isolated release 5bb13854](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/5bb13854419ec3265a16318395b431223e30697d) on `feature/nifty-oi-mrpe-forward-v1`. 8 new tests and 60 existing MP-001 tests passed locally; JavaScript syntax and installer shell syntax verified. VM runtime/source pins, install and first fresh boundary tests remain pending. No existing files, runtime states or services changed by this release. Independent service on loopback :8124, own private state outside repo, frozen V2D Pure OI, two attempts, ACK1 cutoff 13:30 IST. Multi-pattern registry currently has MP-001 only; full and compact timeline views, read-only status API. Independent baseline comparator and V2D-A-OR-BASE union, same gate/exit logic on fresh observed samples (not retrospective earliest-pair fills); no historical entries. Existing FEC continues untouched. MRPE-01/02/03 implementation published, VM verification pending; MRPE-04 compact API delivered, existing OI page wiring deferred to protect live application; MRPE-05 discovery pending; MRPE-06 independent shadow candidate implemented, forward validation pending. Separate service deployment requires preflight and outside-session installation. Do not merge or restart existing service to enable; use release installer.


### MRPE same-port dedicated workspace (2026-12-31)

User confirmed dedicated **Market Regime & Pattern Recognition Engine** page inside Market Lab on existing port 8123 (not an additional UI port or inline OI section). [Revised release 58241322](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/5824132212534977f1a0d9a109de31e156263f44) supersedes the 8124 installer before installation. MRPE now runs headless, publishes a private read-only projection; the API adds only GET /api/nifty-three-strike-oi/mrpe and /market-regime-pattern-recognition, frontend adds the sidebar link and isolated page with session selection, green evidence steps and independent FEC comparison. 16 MRPE tests passed locally; exact archived App and API patch tested; actual VM source pins, frontend build, deployment and fresh session validation remain pending. One controlled hilega-api restart outside market hours is required, no trading worker restarts, no broker execution, no live rule changes. Existing OI context wiring remains pending after forward qualification.

### MRPE deployment receipt and visual refinement (2026-12-31 IST)

User VM reported `MRPE_8123_DEPLOYMENT_PASS` for [27f83f47](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/27f83f472cb5b664faf0ca4e90127238bc2f48f7): 45 tests passed, headless runtime pins and staged frontend build passed, only hilega-api restarted, protected services unchanged, no additional port or broker execution. Screenshot confirms dedicated page and MP-001 (V2D/PURE_OI, maximum two attempts, new ACK1 cutoff 13:30 IST). OUTSIDE_SESSION and zero verified boundaries are not evidence of a live failure or successful forward signal. At this acceptance point, three of six agreed delivery steps complete (independent MRPE, MP-001 policy, dedicated timeline); fourth implemented and deployed (independent assisted-FEC A comparison), but forward qualification pending. Existing OI context wiring and additional market-pattern discovery remain open. Multiple independent future patterns must not be inferred from the existing FEC/CEC strategies.

[Visual-only release c358b879](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/c358b8791dc9499eb5b8006608fc1b96906545c7) refines the dedicated page only: distinct regime colors, responsive KPI cards, readable ACK progress, verified evidence with wall/time/observation ID, invalidation/re-arm display and connected shadow model names. No strategy rules, broker capability, worker source, state files, API routes, existing OI page, or E08 behavior changed. Local Python syntax and 16 MRPE regression checks passed; full VM frontend build, deployment, browser visual acceptance and actual fresh-session evidence remain pending. Installer pins live component/App and package files; only two MRPE frontend sources and hashed assets/index may be installed, with backup, rollback, old assets retained and no service restarts. 

### MRPE visual receipt and individual pattern expanders (2026-12-31 IST)

VM reported `MRPE_VISUAL_DEPLOYMENT_PASS` for c358b8791dc9499eb5b8006608fc1b96906545c7: staged frontend build and same-port read-only API health passed, no service restarts, protected services unchanged, old assets retained, no broker execution. User screenshot confirms the updated bearish regime header. [Pattern expander release 4f18134f](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/4f18134f53f59bd1ccbaea1438f011e848a5c5d7) published: independently collapsed-by-default cards with state retained by pattern/session across poll refreshes, always-visible current attempt ACK count and recorded-evidence progress, live detection status, connected shadow models, accessible disclosure buttons, historical/stale indicators and preserved invalidation/re-arm evidence. 5 new presentation tests and 16 existing MRPE regression tests passed locally. VM subsequently reported MRPE_EXPANDER_DEPLOYMENT_PASS (5 tests passed, staged build passed, protected services unchanged, no restarts and no broker execution). Browser acceptance and fresh-session evidence remain pending. MRPE-04 integration and MRPE-05 pattern discovery remain pending; MRPE-06 forward validation remains open. All earlier roadmap priorities retained.

### COMB-01 independent factorial research release (2026-12-31 IST)

[Release 228d3a96](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/228d3a96b3c730cc038f1780fce3374222c97fc8) published on feature/nifty-oi-pcr-fcw-combined-v1. 10 new tests and 11 FCW lifecycle tests passed locally; pinned prior research dependencies and exact cohort/report signatures. Uses the existing read-only lab.db and authenticated market-evidence journals, writes new daily reports and summary outside the live repo; does not change runtime, services, source ledgers, frontend or broker execution. VM historical replay pending, no new results claimed. Preserve MRPE-04/05/06, DATA-03, PAT-01–04, validation and all other roadmap work.

### MRPE-05 / PAT-04 — 31 December discovery audit (2026-12-31 IST)

Read-only session audit release [2e22c9fa](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/2e22c9fa1cfdd56bf3b2be599bfe525c0d00073e), report identifier `nifty-session-audit-20261231-152242`. All three daily reports saved; console duplicate-policy error fixed in [7534dfd4](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/7534dfd4a503c7ec7abed1abe974ee2bc3e891f1); recovered report confirmed. Each of 29/30/31 Dec had 125/125 verified candles and 124/125 causal pairs. 31 Dec OHLC 25113.45/25275.60/25045.10/25260.30, +146.85 open-to-close. panel_pcr non-null 0/129624 on Dec 31; ladder PCR reconstructed. 31 Dec is discovery only, not an untouched validation day for proposed MP-002 rules.

MP-001 V2C/D reached maximum ACK3 on 31 Dec (attempt 1 invalidated 10:54, attempt 2 ACK1 at 12:45). Exploratory reflected MP-002 V2D halted after attempt 2 invalidation at 10:36. V2C third attempt ACK1 11:24 at 25100, ACK2 12:45 at 25100, ACK3 12:54 at 25100, ACK4 13:03 at 25150, ACK5 13:57 at 25150 (available at 13:57:37 IST). Earlier attempts invalidated at 09:51 and 10:36. The 25150 ACK4 uses the ACK detector's persistence/crossing rules, not a separately emitted fixed-wall CHHAT_TOOTA event. Independent wall lifecycle reports 5 Chhat Toota, 4 bullish retests, 3 Farsh Toota, 3 bearish retests, 8 Farsh Bounce, 6 Chhat Rejection and 9 established role flips. Not trade counts. Matched opening-basket bullish flow flagged 12:36 (net -16.2799L; 2/3 positive changes with negative 9m sum), sign crossed 12:48 (+1.7973L), 12 min later; earlier bullish episodes 12:12 and 12:21 reversed before crossing. 12:45 fixed-wall break at 25100 (PCR .763, net -8.5371L); 12:48 verified retest (PCR .785, Cricket bullish 4); 13:06 break at 25200 (PCR .736, Cricket bullish 6); 13:09 retest (PCR .834). Do not infer a live fill.

Recorded Row E/F/BE30/FEC and both CEC variants had zero entries/positions/closed trades; BE30 124 WAIT decisions (111 recommendation_wait, 13 pcr_directional_threshold). Full per-decision E/F/FEC/CEC rejection/confirmation telemetry still to extract from saved report. Independent HILEGA E08 combined review recorded three modeled closed trades for -50.25 NIFTY points, no broker execution; full_session_verified and spot_tape_continuity_verified false despite all boundaries observed. No change to HILEGA. No OI trades to attribute; the structural research is not a worker trade replay.

**Next:** MRPE-05 MP-002 independently specify and validate V2C vs V2D vs bounded third-attempt and evidence-based re-arm controls; separate discovery from historical/forward testing, compare fixed-wall lifecycle and ACK rule differences, audit early flow false starts, check exact CEC admission blockers (SIG-02/05, PAT-04) and do not relax baseline rules from one day. MRPE-06 live forward validation, MRPE-04 OI context, COMB-01 72-model VM results, DATA-03, four core patterns and all prior tasks remain open. No live changes.

### COMB-01 VM results and CEC decision audit (2026-12-31 IST)

Read-only COMB-01 release 228d3a96, report identifier `nifty-pcr-fcw-combined-20261231-150932`: 50 daily files and summary present; prior FCW E/F identity verified, broker execution false. All 72 configurations recovered from console. Sample: 50 retrospective sessions Sep 28–Dec 29, development 34, later retrospective 15, discovery Dec 29, recent five overlapping the later/discovery groups. All amounts modeled INR, lot 65; cost2 subtracts 2 option points (INR 130) per priced closed trade. DD is gross closed-trade DD, not cost-adjusted. Not actual returns, no aggregate portfolio summation.

| Row | Locked ladder no wall closed / gross / DD / cost2 net | D15_2 ladder no wall closed / gross / DD / cost2 net | D15_2 three-strike no wall gross / DD / cost2 net |
|---|---|---|---|
| E | 53 / 7884.50 / 9548.50 / 994.50 | 85 / 33933.25 / 7146.75 / 22883.25 | 27706.25 / 6366.75 / 16786.25 |
| F | 42 / 3900.00 / 9548.50 / -1560.00 | 74 / 23728.25 / 7185.75 / 14108.25 | 18921.50 / 7501.00 / 9431.50 |
| BE30 | 42 / 5352.75 / 8453.25 / -107.25 | 74 / 23465.00 / 6051.50 / 13845.00 | 18658.25 / 8482.50 / 9168.25 |

D15_2 ladder NONE ranks first in each row on all 50 by cost2. Gross closed-trade DD reductions vs baseline 25.15%, 24.74%, 28.41%; wins 49/85, 41/74, 40/74. Later retrospective D15_2 three-strike NONE ranks first in each row, cost2 E/F/BE30 12041.25/6467.50/9074.00 vs same-basket ladder 9392.50/3818.75/6425.25. Recent five D20_2 three-strike NONE ranks first in each row (14800.50/13416.00/14777.75). These cohorts overlap and are not untouched validation; do not select live PCR mode from retrospective subgroup rankings. D15_1 three-strike NONE is useful selective comparator (all cost2 19136/10933/10981.75; E/F gross DD 5638.75/5664.75). Locked three-strike NONE cost2 negative in all rows (-7322.25/-3887/-3971.50). Strict FIXED_HOLD_10L_9M D15_2 ladder cut E/F/BE30 closed counts 85/74/74 to 9/8/8 and cost2 net to 841.75/-325/-325. Only 4/12 E and 1/12 each F/BE30 fixed-hold variants positive after cost2. Do not promote this universal entry gate; preserve fixed-wall lifecycle for original attribution, retest and pattern-specific research (WALL-01/04, PAT-01–04).

**COMB-01 next:** freeze D15_2 ladder NONE as primary research comparator, D15_2 three-strike NONE as independent challenger, D20_2 three-strike NONE and D15_1 three-strike NONE as secondary comparators; extract 0/1/2/4 point cost sensitivities, exact trade retention and paired factor contrasts from saved summary before shadow promotion; separately run causal unseen-session validation. No existing engine change or live deployment authorized.

**31 Dec decision recovery (SIG-02 / PAT-04):** 124 E/F decisions and 91 each FEC/CEC in saved session. Recovered 12:30–14:00 subset: E/F PCR rejection 12:48, 12:51, 13:03, 13:06, 13:09, 13:12, 13:15; CEC both variants at 12:48/12:51 failed PCR AND candle_break; 13:03 failed prewall, PCR and fixed_wall_oi_fall_2of3; 13:06 failed prewall, PCR and candle_break; at 13:09 all five other recorded CEC gates true and only PCR false. At 12:54 research Cricket bullish 1 but CEC recorded bullish_cricket false, so distinguish exact worker predicates from research signal. 13:09 is a controlled counterfactual candidate, not proof of admission/fill if PCR changed. CEC remains unchanged; compare PCR modes and causal eligibility independently; full decision history, quote/timing/contract proof and costs still needed. COMB-01 tests native E/F/BE30 only, not CEC. MRPE-05/06, DATA-03, MRPE-04, other pending workstreams unchanged.

### Adaptive basket deployment receipt and MP-002 qualification (2027-01-01 IST)

User VM reported D15_SHADOW_DEPLOYMENT_PASS for e621f40014b5f674aedf2094bffb02e70e3a4434 and D15_MONITOR_DEPLOYMENT_PASS for bc08abb5997afa5904ef725fa69cdd19b14c23a7. FCW_D15_2 + ladder PCR / no fixed-wall hold gate runs independently in shadow for adaptive Row E/F/BE30, legacy retained. Unified Trade Monitor integration passed 24 UI regression tests and staged build; broker execution false, protected services unchanged. Outside-session deployment receipts are not unseen-session performance evidence; first fresh-session adaptive data, original wall attribution, actual basket shifts and matched legacy/adaptive forward results still need validation. Historical paired factor and sensitivity review and fixed-wall lifecycle work remain open.

**MRPE-05 / MP-002-QUAL-01:** [Research release 2cc50db8](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/2cc50db86905d9a0693c7343b1dff80f82fabd5d) published on `research/nifty-oi-mp002-qualification-v1`. Synthetic third-attempt, cutoff and original-policy isolation regression passed; 9 existing qualified MP-001 tests passed locally. VM replay pending; no historical qualification claimed. Freeze the exact prior 50 verified sessions (48 excluding 29/30 Dec shown separately) and separate the 31 Dec discovery case. Compare max 2, max 3, unlimited attempts, all with 13:30 IST cutoff for new ACK1, original reflected PURE_OI rules fixed. Report stage counts, invalidations, attempt distributions and observed MFE/MAE (not fills), with independent mirrored Cricket timing comparator. Require exact historical MP-001 baseline identity and saved discovery audit identity; reconcile 31 Dec recorded MRPE events and report exact CEC observation overlap if archives exist. Do not promote on one session or equate reflection with validated bullish trading rules.

**MP-002-CEC-01:** future separate counterfactual Assisted CEC entry/exit qualification at ACK3/4/5, exact worker gates, PCR/Cricket alternatives, priced option samples and costs. Recorded decision overlap is not this qualification. **MP-002-FWD-01:** unseen-session forward observation after retrospective qualification, before any deployment. Preserve MP-001 policy, FEC/CEC workers, MRPE-04/06, fixed-wall lifecycle, four pattern research and all earlier roadmap items.

### COMB-01 / PCR-RECENT-01 — three-session matched PCR qualification (2027-01-01 IST)

[Research release d65803e4](https://github.com/aloknagaonkar/RB-ITOS-AI/commit/d65803e4d0d8f77ac27ba7c8460097138481053a) on `research/nifty-oi-d15-pcr-three-session-v1`: exact dates 29, 30, 31 Dec 2026, both D15_2 ladder and three-strike PCR, fixed-wall gate NONE, separate E/F/BE30 state and original COMB-01 causal pairs/entry/exit rules. Require 29 Dec full two-mode decision, shift, trade and open-position identity with archived COMB-01. Report per-day and combined modeled gross/cost0/1/2/4 INR, unpriced/open entries, retained winners, avoided losses, additional trades, exact original entry wall and reasons for changed admissions. Locally passed embedded comparator checks and 10 original COMB-01 tests; VM replay pending. Separate CEC recorded-gate diagnostic changes only PCR on exact worker sample and original fixed opening basket, including 31 Dec 13:09; no CEC simulated admission, profitability or gate relaxation. Keep Ladder D15 shadow current, no new shadow deployment from this test. Unseen-session comparison, independent FEC/CEC replays and regime-conditioned PCR research remain open. Preserve priority 2 fixed-wall lifecycle and MP-002 qualification.

| Version | Date (IST) | Change |
|---|---|---|
| 1.0 | 2026-12-30 | Consolidated all identified OI research, operational gaps, qualification criteria and independent HILEGA boundaries into one master roadmap. |
| 1.1 | 2026-12-30 | Recorded the exploratory 57-session ACK re-arm comparator and PCR/causality qualification blockers. |
| 1.2 | 2026-12-30 | Recorded verified-input eight-variant PCR/Cricket comparison; retained pure OI comparators and gate-timing qualification tasks. |
| 1.3 | 2026-12-30 | Recorded strong/weak MP-001 distribution, two-attempt retention, forensic publication and explicit follow-up task IDs; preserved all previous workstreams. |
| 1.4 | 2026-12-30 | Recorded completed frozen forensic replay, ACK4 hypotheses, exceptions, missing evidence and fixed-horizon qualification tasks. |
| 1.5 | 2026-12-30 | Published combined ACK4 Cricket/wall OI, ACK3 net-negative and fixed-horizon research runner; VM comparison pending; retained outstanding gate timing and magnitude work. |
| 1.6 | 2026-12-30 | Recorded combined 50-session ACK quality VM results, strong-case retention, fixed-horizon evidence and remaining qualification tasks; no live rule changes. |
| 1.7 | 2026-12-30 | Published causal MP-001/FEC overlap, frozen horizon and ACK3 event review; VM results pending; no live changes. |
| 1.8 | 2026-12-30 | Recorded completed MP-001/FEC causal overlap, all-horizon review and ACK3 event differences; optional context hypotheses and pending forward research retained. |
| 1.9 | 2026-12-31 | Published separate MP-001-assisted FEC admission experiments and baseline-preserving unions; VM results pending. |
| 2.0 | 2026-12-31 | Recorded 50-session assisted FEC results and scalable MRPE registry/timeline UI requirements; forward and implementation work pending. |
| 2.1 | 2026-12-31 | Published standalone MRPE and assisted FEC shadow release; VM qualification, existing OI wiring and forward research pending. |
| 2.2 | 2026-12-31 | Replaced uninstalled standalone 8124 interface with dedicated MRPE workspace on 8123, headless worker; VM checks pending. |
| 2.3 | 2026-12-31 | Recorded successful dedicated 8123 deployment, forward and integration acceptance gaps, and scoped visual refinement release; preserved all original OI workstreams. |
| 2.4 | 2026-12-31 | Recorded visual deployment receipt and published per-pattern expanders with live/recorded evidence separation; VM acceptance pending. |
| 2.5 | 2026-12-31 | Recorded expander deployment receipt; corrected basket/PCR attribution and published 72-model COMB-01 research runner, VM replay pending. |
| 2.6 | 2026-12-31 | Recorded recovered three-day read-only audit; MP-002 third-attempt discovery, PAT-04 structural events, OI flow and zero OI shadow entries; exact rejection audit and independent qualification pending. |
| 2.7 | 2026-12-31 | Recorded completed COMB-01 72-model results, primary/challenger research comparators, fixed-hold rejection and CEC gate evidence; paired/forward qualification remains pending. |
| 2.8 | 2027-01-01 | Recorded adaptive D15 shadow and monitor deployment receipts; published isolated MP-002 three-policy validation, VM and unseen-session results pending. |
| 2.9 | 2027-01-01 | Published paired D15 PCR replay for 29/30/31 December and exact recorded CEC gate diagnostic; VM results pending. |
