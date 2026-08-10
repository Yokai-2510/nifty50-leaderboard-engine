# Session recorder

Captures the full trading session — every stock and every subscribed option
strike — to CSV, for offline strategy research. Nothing in the live trading
path depends on it; it is a read-only HTTP consumer of the running service.

| File | Role |
|---|---|
| `~/tape2.py` | the recorder; cron `40 8 * * 1-5` |
| `~/tape_audit.py` | post-open integrity check; cron `20 9 * * 1-5` |
| `/market/tape` | the endpoint it reads (`Backend/services/api_server.py`) |
| `~/tape/` | output, gzipped at EOD, pruned at 14 days |

Replaces `wide_recorder.py` and `chain_recorder.py`, retired 2026-08-11.

---

## 1. What the old recorders lost

### 1.1 They started at 09:10

Pre-open order collection (09:00–09:08), the settlement auction (09:08–09:12)
and the equilibrium price it produces were never recorded. The opening price is
*discovered* in that auction — anything reacting to the gap is reacting to
something already knowable at 09:08.

An earlier option-side battery was also anchored to 09:10 rather than 09:15,
so every mark was measured pre-open. It produced identical results across
symbols and velocities of exactly 0.500 before the cause was found.

### 1.2 They recorded no freshness marker

The screener endpoints are computed by the signal generator and keep serving
their last computed rows once it stops. A row taken at 08:51 against a dead
socket is indistinguishable from a live one, because the only timestamp in the
old tapes was the recorder's own wall clock.

This is not hypothetical. Probing the box at 02:44 on 2026-08-11 returned a
full 50-symbol `/screener/triad` payload whose internal `ts` was 15:29 the
previous day.

The same blindness cost ODC directly: `open` sits at `prev_close` until a
symbol's opening trade prints, and on 2026-08-10 that was true of 18 of 50
symbols for the entire first five minutes. See `ODC.md` §3.

### 1.3 Option volume was null in every chain tape

```python
"volume": leg.get("volume")      # the feed parser writes leg["vtt"]
```

`volume` is not a key the websocket layer ever sets. The column existed, was
scored by the metric battery, and was empty throughout.

Also never captured, all present on the leg: `ltt`, `ltq`, `atp`, `tbq`,
`tsq`, `rho`, and both OHLC blocks. **`d_high` is the option's own session
high** — the number the entire exit question turns on, which previously had to
be fetched back from the broker's historical API one instrument at a time.

### 1.4 Fixed cadence

1s all day: too coarse where resolution matters, and 280 MB/day of redundancy
where it does not.

---

## 2. What "every tick" can and cannot mean

**The engine does not receive a tick stream, and neither can the recorder.**

`brokers/upstox/websocket.py`, the hot path:

```python
def on_message(msg):
    for key, data in feeds.items():
        state["market_data"]["_raw_feeds"][key] = data   # OVERWRITE, no queue
```

A separate thread then sweeps the entire map and sleeps 1 ms. Measured against
the real instrument counts:

```
full sweep         8.69 ms/cycle   ->  115 Hz
  stocks only      0.10 ms
  options          8.59 ms
```

So the strategy sees **last-known-value refreshed every ~10 ms**, never a tick
sequence. Two updates for the same instrument inside one cycle: the first is
gone before anything reads it.

That is not a client defect. **Upstox v3 "full" mode is a snapshot stream** —
LTP, 5-level depth, OHLC and greeks pushed roughly once per second per
instrument — not a trade-by-trade tape. There is no per-tick feed on this
channel to capture at any polling rate.

What *is* fully capturable is every distinct packet.

> The option sweep is 8.59 of the 8.69 ms and holds `locks["market_data"]`
> throughout — the same lock `on_message` needs. 86% of every cycle holds it,
> so an arriving message can block for up to ~8.7 ms.

### 2.1 Cadence

| Window | Interval | Width | Purpose |
|---|---|---|---|
| 08:40 – 09:15 | 1.0s | all strikes | pre-open, settlement, gap discovery |
| 09:15 – 09:20 | **0.1s** | all strikes | everything the feed pushes |
| 09:20 – 09:45 | 1.0s | all strikes | |
| 09:45 – 15:35 | 1.0s | ATM ± 3 | enough to price exits |

10 Hz across the open is ~10× the push rate, so a packet cannot be missed by
sampling. 08:40 is chosen because the trading service brings the websocket up
at 08:30 (phase 2 = premarket 08:00 + 30 min offset), so the feed is live with
margin and 08:55 and 09:09 are both captured continuously rather than snapped.

Before 08:30 the endpoint returns empty lists and the recorder writes a meta
row with `n_stocks=0`. That row *is* the evidence of when data started flowing.

### 2.2 Change-detection, not slower sampling

A row is written only when something about that instrument actually moved:

```python
O_KEY = ("ltp", "ltt", "bid", "bid_qty", "ask", "ask_qty", "oi", "volume",
         "tbq", "tsq", "buy_vol", "sell_vol")
```

Greeks and IV are deliberately excluded from the key — they are recomputed
continuously off spot, so including them would defeat dedup entirely and write
every strike on every scan.

Because duplicates are dropped, **the poll rate does not inflate the output** —
raising it only narrows the window in which two updates could collapse into
one. 10 Hz costs no more disk than 1 Hz on a quiet instrument.

---

## 3. Freshness is recorded, not inferred

Every option row carries `ltt`, the exchange's own last-trade time.

`meta_<date>.csv` carries one row per scan:

| Column | Meaning |
|---|---|
| `market_status` | the service's own view: CLOSED / PRE_OPEN / OPEN |
| `ws_age` | seconds since the websocket processor heartbeat |
| `feed_ts` | **the broker's own packet clock** (`msg["currentTs"]`, epoch ms) |
| `feed_lag_ms` | `now − feed_ts` — true broker-to-us latency, per scan |
| `n_raw_feeds` | instruments currently present in `_raw_feeds` |
| `triad_ts` | the screener snapshot's internal timestamp |
| `n_stocks`, `n_options` | rows the endpoint returned |
| `n_stock_written`, `n_opt_written` | rows that survived dedup |
| `build_ms`, `fetch_ms` | endpoint and round-trip cost |
| `err` | exception text, if the scan failed |

Any analysis can therefore filter to scans where the feed was demonstrably
live, instead of assuming it.

`feed_ts` is what makes packet loss *measurable*: if it advances by more than
one push interval between consecutive scans, a packet was collapsed. Without
it, "are we seeing every update?" is unanswerable from the tape.

### 3.1 Latency, end to end

| Stage | Cost |
|---|---|
| websocket message → `_raw_feeds` | microseconds |
| `_raw_feeds` → strategy-visible state | ~10 ms (measured, §2) |
| ODC scan cadence | **1000 ms** — `_process_odc`: `now - last_run < 1.0` |
| `min_confirm_scans: 2` | +1 s, so 2 s minimum to lock |

The binding constraint is the 1 Hz strategy scan, not the feed — the feed is
about 100× faster than the thing consuming it. That is adequate for ODC, whose
entries fire at +13–70 s against a 0.5% excursion over minutes. It would not be
adequate for anything scalping.

Execution *pricing* has cost far more than execution *speed*: mid-based limits
rejected 7 of 8 ODC signals on 2026-08-07; switching to ask filled 7 of 7.

---

## 4. Output

`stk_<date>.csv` — 11 columns: `ltp vwap volume ltt open high low prev_close
change_pct`, plus `ts` and `symbol`.

`opt_<date>.csv` — 37 columns per strike:

| Group | Columns |
|---|---|
| identity | `symbol side strike is_atm spot` |
| trade | `ltp ltt ltq prev_close volume atp` |
| book | `bid bid_qty ask ask_qty tbq tsq` |
| position | `oi` |
| greeks | `iv delta gamma theta vega rho` |
| daily OHLC | `d_open d_high d_low d_close d_volume` |
| 1-min OHLC | `m_open m_high m_low m_close m_volume` |
| flow | `buy_vol sell_vol` |

`buy_vol`/`sell_vol` are aggressor-classified by the quote rule (Lee-Ready) on
each `Δvtt`, accumulated in the feed layer — not raw volume split.

Files are gzipped in place after `STOP_AT` (roughly 6×), not streamed
compressed, so a killed process still leaves a readable tape.

---

## 5. Audit

`tape_audit.py` runs at 09:20 into `/tmp/tape_audit.log` and reports:

- row counts per file
- **any column that is entirely null**, or under 5% filled
- the first scan that returned data, with `market_status` and `ws_age`
- when `market_status` became OPEN
- scans that errored

The null-column check exists specifically because option volume was silently
empty for three sessions. A column that dies now surfaces the same morning
rather than at analysis time.

---

## 6. Sizing

The full subscribed chain is ~1,577 rows and the endpoint builds it in 0.09s,
so width is not the constraint — cadence and dedup are.

Roughly 1.6 GB/day uncompressed, ~270 MB gzipped. The recorder prunes
`~/tape` at 14 days; nothing else covers that directory.

---

## 7. Operating notes

- The recorder is read-only over `127.0.0.1:8080`. It cannot affect trading.
- `TAPE_DIR` overrides the output directory; `TAPE_PHASE` forces one cadence
  (`preopen` / `open` / `early` / `session`) for dry runs outside market hours.
- **Restarting the trading service leaves a duplicate process.** SIGTERM makes
  the old run_loop take its restart path and spawn a replacement, which is
  reparented to init when the old one exits; an explicit relaunch then makes a
  second. Two engines both enter phase 1 at 08:00 and both would trade. After
  any restart, keep only the process owning `:8080` — `scripts/recorder` has no
  role here, see the restart procedure in the runbook.
- Never analyse a tape on the box. It has 1.9 GB of RAM, and loading
  718,100 × 73 into it once already triggered the OOM killer during market
  hours. `scp` the file down and work locally, or stream it.
