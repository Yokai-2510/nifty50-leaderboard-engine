# TRIAD — Flow–Structure Alignment Strategy (S5)

> **v3 (2026-07-18) — Qualified Ignition.** v2's persistence windows removed:
> observation-lag is not assurance (alpha decays while you watch). Signs are
> instantaneous again (v1 speed); continuation is demanded from MECHANISMS
> readable on the current tick:
> * **Impact efficiency**: |move since open| per unit of net flow, z-scored
>   across the 50 — high = thin opposition ahead. Its inverse is the
>   **absorption veto/exit**: top-decile flow with bottom-decile progress.
> * **Wall breach**: walls are state-aware — heavy call writing ABOVE spot
>   vetoes; the same wall BREACHED makes its writers forced buyers (the
>   strongest entry event). Levels are the max-OI strikes themselves.
> * **Fresh commitment**: OI building on the winning side since open.
> * **Frontier**: entries only at new session extremes — price discovery,
>   not mid-range bounces.
> CONFIRM = core six unanimous + eff_z>0 + no absorption + (breach OR
> frontier+commitment+rising RS z). Exits are reversal EVIDENCE: absorption,
> DV+DA both adverse, or spot back through the ignition level (structural
> stop). No timers anywhere; SL −22% / trail +8%/4% as the risk envelope.
> Per-symbol daily budget 2; pending-entry race fixed. v2's 120s/300s
> windows are retired.

Intraday options strategy for the Nifty-50 constituent universe.
**Price decides direction; option flow confirms; option structure vetoes.**
No tunable signal constants — every input is a **sign** (comparison of two
market-generated numbers) or a **cross-sectional rank** against the other 49
stocks. Timing is event-driven; there is no privileged time window.

The three layers and whose behaviour each one reads:

| Layer | Reads | Actor it represents |
|---|---|---|
| **PRICE** — the referee | spot vs VWAP, rank velocity | everyone |
| **FLOW** — the fuel | DV, DA (derivatives of aggressor flow; never cumulative ND) | option buyers — the impatient crowd |
| **STRUCTURE** — the walls | OI change × premium change, per side | option writers — the informed, hedged side |

---

## 1. Data Required

| Data | Used for | Already available via |
|---|---|---|
| Tick spot price, prev close, per-stock VWAP | S1 session control, TRAP regime | websocket stock feed |
| Live leaderboard + rank history | S2 rank velocity, TRAP regime | leaderboard module |
| Aggressor-classified option flow: ND, DV, DA per stock | S3/S4 flow, TRAP mass + trigger | option-flow accumulators |
| Option chain per stock: OI, premium (LTP), bid/ask per strike per side | S5/S6 structure, strike selection, uncertainty skip | chain subscriptions |
| Cross-sectional snapshots of \|DV\| and \|ND\| across all 50 | "strong" definitions, selection | computed from the above |

No new data sources. DV/DA sampling cadence and OI poll interval are shared
measurement infrastructure, not strategy parameters.

---

## 2. Entry Logic

Six signs per stock per tick; bearish is the exact mirror:

| # | Signal | Bullish when |
|---|---|---|
| S1 | Session control | spot > VWAP |
| S2 | Relative strength | rank velocity positive |
| S3 | Flow now | DV > 0 |
| S4 | Flow building | DA > 0 |
| S5 | Floor forming | PE OI ↑ while PE premium ↓ (puts being **written** below) |
| S6 | No ceiling | NOT (CE OI ↑ while CE premium ↓) (no calls being **written** above) |

A sign is *established* from its last zero-cross/flip — no time windows.

Each stock is always in exactly one regime:

**CONFIRM — trade with the move.**
All six agree → enter on the tick the last one flips true.
All bullish → **CE** · all bearish → **PE**.

**TRAP — trade the forced exit.**
Cumulative ND strongly one side (top of the \|ND\| cross-section) while price
sits on the **other** side of VWAP with rank deteriorating → that crowd of
option buyers is losing, and premium decay forces them out; their exit fuels
the move against them.
- Trapped call buyers → enter **PE** on the tick DV crosses **negative**.
- Trapped put buyers → enter **CE** on the tick DV crosses **positive**.
- Never enter while the trapped crowd is still pressing (DV still on their side).

**NOISE — do nothing.** Mixed signs. Most stocks, most of the time.
Zero trades on a flat day is correct behaviour.

---

## 3. Entry Filters

Applied after a regime fires, before the order:

| Filter | Rejects when | Why |
|---|---|---|
| Uncertainty skip | CE **and** PE ATM premiums both rising | IV repricing, not direction — untradeable |
| Structure veto | wall being written against the side (S6 mirror) | informed writers on the other side |
| Cross-sectional strength | qualifier is not near the top of the \|DV\| ranking among today's qualifiers | universe sets the bar daily — no fixed 20L |
| Capacity | side/total position caps full | capital policy |
| Quote sanity | existing stale-tick guard (live two-sided book, sane spread) | never enter off a dead book |
| One position per stock | symbol already open under S5 | no pyramiding |

Every rejection is logged with the failing signal(s) so the truth table is
auditable per stock per day — a TRIAD non-entry must never be silent.

---

## 4. Order & Instrument Criteria

**Instrument:** nearest-expiry stock option, CE/PE per the regime.

**Strike selection — tradeability rank, not a fixed offset.**
Candidates are the strikes the platform already subscribes around ATM. Rank
candidates cross-sectionally and pick the best **executable** strike:

1. **Spread rank** — tightest relative spread `(ask − bid) / mid`. This is the
   real cost of being wrong; momentum trades pay the spread twice.
2. **Depth/activity rank** — highest traded volume + book depth at the tick.
   Liquidity clusters at the strikes the market is actually using today.
3. Tie-break toward **higher |delta|** (ITM side): for a momentum trade the
   option must track the stock — premium response per rupee of underlying move
   beats lottery leverage.

No hardcoded "ITM-2": on a liquid name the winner is usually ATM/ITM-1; on a
thin name the ranking automatically avoids the strikes that would stale-tick.

**Orders** (execution policy, shared with other strategies):
- Entry: LIMIT priced at **ask** + slippage buffer, IOC — marketable, fills or dies.
- Exit: LIMIT priced at **bid** − buffer, DAY.
- Product intraday (I); quantity = `lot_size × lots`.

---

## 5. Exit Conditions

The layer that confirmed the entry is the layer that exits it — first flip wins:

| Exit | Trigger |
|---|---|
| Flow flip | DV crosses zero against the position |
| Session flip | spot recrosses VWAP against the position |
| Structure flip | supporting wall stops building (S5 sign flips) |
| Risk backstop | stop-loss / trailing / EOD square-off (capital policy) |

No profit target: the trade is over when the alignment is over, not at an
arbitrary percentage.

---

## 6. Why each rule exists (failure it makes impossible)

| Rule | Prevented failure |
|---|---|
| Direction from price only | CE on a falling stock (2026-07-14: every ND-threshold CE red) |
| Flow as derivative (DV/DA), never cumulative ND | entering after the move (COALINDIA 09:43 — ND decaying, DV −1332, DA −6551, rank 1 → 6) |
| DA required | buying decelerating flow — exhaustion tops |
| Structure veto | buying into a ceiling informed writers are selling |
| Both-premiums-rising skip | trading direction during uncertainty repricing |
| Cross-sectional thresholds | one fixed number meaning opposite things on quiet vs wild days |
| TRAP waits for the DV crack | fading a crowd that is still pressing |
| Tradeability-ranked strikes | stale-tick rejects and uncrossable spreads on thin names |

**Parameters: signal = none. Risk = position caps, SL/trailing, EOD time.**
