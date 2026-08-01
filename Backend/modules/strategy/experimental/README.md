# Experimental strategies — TRIAD v6 / ODC v4

Not wired into the engine. `signal_generator` imports `strategy.triad` and
`strategy.odc`, which are the versions that traded on **2026-07-24** (TRIAD
+Rs 25,512 over 28 trades — the only profitable TRIAD session on record). These
files are the later ground-up rebuild, parked here intact.

| file | was |
|---|---|
| `triad_v6.py` | `modules/strategy/triad.py` at commit c11d3ba |
| `odc_v4.py`   | `modules/strategy/odc.py` at commit c11d3ba |

`scoring.py` is NOT here: it stayed in `modules/strategy/` because
`order_management.py` uses it for the paper fill model, which is kept.

## What these are

**TRIAD v6** — pullback continuation. `NEUTRAL -> TRENDING -> PULLBACK ->
RESUMPTION`. Enters when an established leg resumes after a pause that happened
on *lighter* volume than the leg itself (compared as medians). Selection is a
percentile rank of a composite over four independent families rather than a
chain of mandatory conditions.

**ODC v4** — opening-range break. Buys a participated, one-directional break out
of the first ~75 seconds' range, using the range itself in place of session
VWAP/ATR and each stock's own opening volume rate as the participation baseline.

## Why they were parked

They ran live on 2026-07-30 and 07-31 and lost money (-11,356 and -3,314 on
TRIAD). Several defects were found and fixed during those sessions — see the
commit history for 11330b7, 7925024, fd8bed1, c11d3ba — but the versions never
outperformed the 07-24 code, so the live slot went back to what demonstrably
worked.

Known-good behaviour, verified by the tests in `Backend/tests/experimental/`:
the cost gate rejects a 0.4% underlying move and passes a 1% one; the pullback
volume comparison uses medians so a single large print cannot flip it;
invalidation is geometric, never score-based.

## Running their tests

    cd Backend && ./.venv/bin/python -m unittest discover -s tests/experimental -t .
