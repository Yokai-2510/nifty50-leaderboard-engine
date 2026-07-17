# ODC — Opening Drive Capture (S6)

A trader's specification. Not an implementation manual — this is what the
strategy believes, what it hunts, and how it behaves through a session.

---

## The trade in one paragraph

Every morning, the opening auction leaves unfinished business. Institutions
that repriced a stock overnight rarely complete their size in the pre-open —
the leftover pressure has to transact in the first seconds of continuous
trading, and it drags price with it. That burst — the **opening drive** — is
the most reliable directional move of the day and it is over in minutes. ODC's
job is to identify, before or within seconds of the bell, the **two or three
stocks being driven hardest and cleanest**, buy the option on the **side the
drive is pushing**, harvest the burst, and get out when the drive dies. It
never waits for the day to "develop." The day's best information density is
09:15:00–09:15:45, and that is the entire hunting window.

## Why the edge exists

- **Auction mechanics, not prediction.** An unbalanced open must resolve — the
  residual buyers/sellers who didn't fill in the auction keep hitting the book
  after the bell. That flow is obligated, not optional. Riding it is closer to
  standing downstream of a dam release than forecasting weather.
- **The option book tells you the side.** In a genuine drive, one option side
  gets bought violently while the opposite side decays at once — CE and PE
  premiums *diverge*. In chop, both sides leak theta and neither dominates.
  The divergence is simultaneously a lie detector (is this real momentum?)
  and a compass (which way?).
- **The field defines "strong."** Nothing in ODC compares a stock to a fixed
  number. Every measure is scored against the other 49 stocks *right now* —
  the day's own distribution decides what counts as extreme. Quiet days
  produce weak leaders and small size; wild days produce screaming leaders.
  There are no tuned thresholds to go stale.

---

## The session, as ODC lives it

### 09:00 – 09:15 — Priors (the three fixed points)

From **yesterday's close → 09:09 settlement → 09:15 open**, each stock gets a
*prior*: how big is the gap, and — more telling — did the pressure **build
across the three points or fade**? A +1% gap still extending at the open
outranks a +2% gap that gave half back by 09:09. The prior seeds the ranking;
it never decides alone. (This is precisely the lesson of the failed gap-only
bootstrap: the gap is the auction's *price*, not its *intent*.)

### 09:15:00 onward — The live read (every tick, all 50 stocks)

Four questions, each answered relative to the whole field:

| Question | Measure (all constant-free) |
|---|---|
| Is it moving **cleanly** or just moving? | **Trend efficiency** — net move ÷ total path travelled. A straight line scores ~1, a scribble ~0. The single best trend-vs-chop separator there is. |
| Is it **pulling away from the field**? | The *slope* of its cross-sectional z-score — outperforming, and by more every tick. A flat or peaking z is momentum already spent. |
| Is the drive **still alive**? | Price velocity still rising into this moment — acceleration, not just speed. |
| Is **real size** behind it? | Volume *accelerating*, and price holding one side of its own VWAP without recrossing. |

Composite the four with the pre-open prior → one **momentum-quality score**
per stock, re-ranked every tick.

### Direction — three votes, no single point of failure

For any candidate, three live signals vote on the side:

1. **Spot drive** — where the stock is actually going (sign of net velocity).
2. **Premium divergence** — which option side is *rising* while the other
   *decays*: `d(CE)/dt − d(PE)/dt`.
3. **Aggressor flow divergence** — which side is being *bought* aggressively
   (net-buy velocity CE vs PE).

Unanimity = high conviction. Disagreement = the flow vote leads (aggressive
options flow front-runs spot by seconds), or the candidate is passed over.
If **both premium sides rise together**, that is uncertainty being repriced,
not direction — automatic veto, no trade in that name.

### Entry — conviction-triggered, 45-second ceiling

There is **no waiting period**. The score and the votes run from the first
tick, and a slot fires **the instant its candidate locks conviction**:

- clearly separated from the field (top of the live cross-section, not
  marginally ahead), and
- all three direction votes agreed, and
- that state has *held* for a handful of consecutive ticks — no one-tick
  flickers.

An explosive open confirms in 6–10 seconds — enter at 09:15:08 with the edge
intact. A hesitant open rides toward the ceiling. **45 seconds is the
deadline, not the plan**: if a slot hasn't locked by then, take the
top-ranked candidate as it stands, at reduced size. Slots are independent —
a clean leader never waits for a slow second candidate.

Selection is a **ranking, never a filter**: the top 2 exist every day by
construction. Conviction controls *when* and *how big*, not *whether*.

### The instrument

ATM or one strike in-the-money — the option must **track the stock**
(delta ~0.6–0.7), because the trade is the underlying's drive, not a
leverage lottery. Prefer the strike with the tightest spread and deepest
book; at the open, spreads are the tax, and a marginal drive doesn't cover a
wide one. Entry at the ask, immediate-or-cancel: fill instantly or not at all.

### The exit — harvest the burst, never marry it

The drive exhausts in minutes. Exit on the **first** of:

| Exit | Meaning |
|---|---|
| **Momentum death** | Spot acceleration flips against the position, or the CE/PE divergence stops widening and starts closing — the thing that got you in has reversed. The truest exit. |
| **VWAP loss** | Price recrosses its session VWAP against you — the session's money no longer agrees. |
| **Trailing stop** | Loose SL ≈ −22%, trail arms at ≈ +8% and follows at ≈ 4%. Validated on this platform's own trades: the winners **dip before they run** (avg −2% trough, then +17% run), so the stop must be loose enough to survive the dip and the trail tight enough to keep the spike. |
| **Hard time-out** | If nothing has resolved within minutes, the overhang wasn't there. Out flat. Never hold an opening-drive trade into the mid-day drift. |

---

## What good and bad days look like

**A good day:** one or two names gap with building pressure, print a straight
first 20 seconds on accelerating volume, one option side rips while the other
bleeds. Entries at ~09:15:10–30, exits between 09:18 and 09:35 on trail or
divergence-contraction. Two trades, done before breakfast.

**A bad day:** balanced auction, gaps fade by 09:09, opens are scribbles with
low efficiency scores everywhere. ODC still enters its two ranked candidates
(at ceiling, reduced size) — and the trailing stop / time-out cuts them
quickly and cheaply. The strategy's promise on a dead day is not profit; it is
**small, fast, bounded losses**.

**The failure it is built to avoid** (real trade, 2026-07-16): HDFCLIFE gapped
up, gap-only logic bought the CE at 09:15:07, the premium never ticked green
and bled −9%. ODC's reads — spot velocity negative, PE outrunning CE, flow on
the put side — would have voted **PE or pass**, never that CE.

## Honest risks — read before trusting it

- **The open is the most expensive moment to trade.** Widest spreads, IOC
  misses, slippage beyond any buffer. This is exactly why ODC takes only the
  *extreme* two names: a marginal drive can't pay the open's toll. Expect live
  results meaningfully below paper until fill quality is proven.
- **Early entries stand on few ticks.** A 8-second confirmation is a real but
  noisy read; the persistence requirement is the only thing between you and a
  flicker. On thin option books the flow votes degrade — thin names
  self-exclude, accept that.
- **This edge is crowded at scale.** Opening imbalance strategies are
  well-known; the defence here is the 50-stock niche, options expression, and
  ruthless selectivity — not secrecy.
- **Validation first.** Before live capital: replay past opens, check that
  (a) top-2 by *efficiency/acceleration* beats top-2 by *gap* on forward
  2–10-minute option P&L, and (b) the three-vote direction beats gap-sign.
  If (a) fails, the 45s read adds nothing and the design reverts to pre-open
  priors only.

## Discipline card

- Two slots. Ranked candidates, never "no trade" — but size follows conviction.
- Direction needs the votes, never the gap alone.
- In by 09:15:45 at the latest. Out in minutes. Never carry the trade into the
  drift. Never re-enter a name after its drive dies.
- Uncertainty veto (both premiums rising) is absolute.
- The trail, once armed, is never widened. The SL is never loosened intraday.
