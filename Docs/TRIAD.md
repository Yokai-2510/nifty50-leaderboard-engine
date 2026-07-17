# TRIAD — Flow–Structure Alignment Strategy (S5)

> **v2 (2026-07-17) — continuation semantics.** v1 keyed on instantaneous
> 1-second signs: 35 trades in 10 minutes, median hold 2s, friction-dead.
> v2 keeps the three layers but moves every measurement to the timescale of
> sustained moves:
> * A flow/VWAP sign only counts once **held since its last flip for the
>   persistence window** (default 120s). Applies to entries AND exits — and
>   auto-quarantines the chaotic first minutes.
> * STRUCTURE (walls) is **anchored to the session open**, not the previous
>   scan: a floor is put OI built since open with put premium down since open.
> * **Entries are events**: CONFIRM fires only when unanimity FORMS; a TRAP
>   episode fires once and re-arms only after the episode ends. Per-symbol
>   daily entry budget (default 2); pending entries count as open (race fix).
> * **Exits matured**: alignment exits honoured only after min-hold (default
>   300s); flow exit needs the established DV sign against the position AND
>   DA agreeing. SL/trailing run from second zero: SL −22%, trail arms +8%,
>   distance 4% — the envelope validated on 92 ND trades (winners trough
>   ~−2% then run ~+17%).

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
