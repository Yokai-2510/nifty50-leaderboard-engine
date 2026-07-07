import { useCallback, useEffect, useRef, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";

type AnalyticsTab = "live_lb" | "pre_market" | "post_settlement" | "market_open" | "eod" | "option_volume" | "overtakes" | "volume_overtakes";
type LeaderboardSide = "gainers" | "losers";

const TABS: { id: AnalyticsTab; label: string }[] = [
  { id: "live_lb", label: "Live Leaderboard" },
  { id: "pre_market", label: "Pre Market" },
  { id: "post_settlement", label: "Post Settlement" },
  { id: "market_open", label: "Market Open" },
  { id: "eod", label: "EOD" },
  { id: "option_volume", label: "Option Volume" },
  { id: "overtakes", label: "Overtake Logs" },
  { id: "volume_overtakes", label: "Volume Overtake Logs" },
];

const SNAPSHOT_MAP: Record<string, string> = {
  pre_market: "pre_market_leaderboard",
  post_settlement: "post_settlement",
  market_open: "market_open",
  eod: "eod",
};

function formatNum(v: number | undefined): string {
  if (v === undefined || v === null) return "-";
  return new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 }).format(v);
}

function pctClass(v: number | undefined): string {
  if (!v) return "";
  return v >= 0 ? "text-success" : "text-danger";
}

function formatPct(v: number | undefined): string {
  if (v === undefined || v === null) return "-";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

function formatVolume(v: number | undefined): string {
  if (v === undefined || v === null || v === 0) return "-";
  if (v >= 1_00_00_000) return `${(v / 1_00_00_000).toFixed(1)}Cr`;
  if (v >= 1_00_000) return `${(v / 1_00_000).toFixed(1)}L`;
  if (v >= 1000) return `${(v / 1000).toFixed(1)}K`;
  return String(v);
}

function formatVolCell(v: number | undefined): string {
  const n = Number(v ?? 0);
  if (n === 0) return "0";
  return formatVolume(Math.abs(n));
}

function formatDelta(v: number | undefined): string {
  const n = Number(v ?? 0);
  if (n === 0) return "0";
  return `${n > 0 ? "+" : "-"}${formatVolume(Math.abs(n))}`;
}

// DV (contracts/sec) and DA (contracts/sec²): signed, compact above 1000.
function formatRate(v: unknown): string {
  if (v === undefined || v === null) return "-";
  const n = Number(v);
  if (Number.isNaN(n)) return "-";
  if (n === 0) return "0";
  const abs = Math.abs(n);
  const body = abs >= 1000 ? formatVolume(abs) : abs.toFixed(abs < 10 ? 2 : 1);
  return `${n > 0 ? "+" : "-"}${body}`;
}

// Flow Ratio: bullish flow ÷ bearish flow; >1 bullish (green), <1 bearish (red).
function formatFr(v: unknown): string {
  if (v === undefined || v === null) return "-";
  const n = Number(v);
  return Number.isNaN(n) ? "-" : n.toFixed(3);
}

function frClass(v: unknown): string {
  const n = Number(v);
  if (v === undefined || v === null || Number.isNaN(n)) return "";
  return n >= 1 ? "text-success" : "text-danger";
}

function formatOvertakeTime(value: unknown): string {
  if (value === undefined || value === null || value === "") return "-";
  const text = String(value);
  // Try to extract HH:MM:SS and optional milliseconds from ISO or time string
  const match = text.match(/T?(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,3}))?/);
  if (match) {
    const ms = match[4] ? match[4].padEnd(3, "0") : "000";
    return `${match[1]}:${match[2]}:${match[3]}.${ms}ms`;
  }
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  const ss = String(date.getSeconds()).padStart(2, "0");
  const msVal = String(date.getMilliseconds()).padStart(3, "0");
  return `${hh}:${mm}:${ss}.${msVal}ms`;
}

function displayOvertakeNewRank(evt: Record<string, unknown>): string {
  const category = String(evt.category ?? "").toUpperCase();
  const newRank = evt.new_rank ?? "-";
  if (category === "LOSER" && Number(newRank) === 1) return "50";
  return String(newRank);
}

function downloadOptionVolumeCsv(rows: Record<string, unknown>[]): void {
  if (!rows || rows.length === 0) return;
  const cols: [string, string][] = [
    ["symbol", "Symbol"],
    ["ce_buy_volume", "CE Buy Vol"],
    ["ce_sell_volume", "CE Sell Vol"],
    ["ce_delta", "CE Delta"],
    ["pe_buy_volume", "PE Buy Vol"],
    ["pe_sell_volume", "PE Sell Vol"],
    ["pe_delta", "PE Delta"],
    ["nd", "Net Delta"],
    ["dv", "Delta Velocity /s"],
    ["da", "Delta Accel /s2"],
    ["fr", "Flow Ratio"],
  ];
  const esc = (v: unknown): string => {
    const s = v === undefined || v === null ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const header = cols.map(([, label]) => label).join(",");
  const body = rows.map((r) => cols.map(([key]) => esc(r[key])).join(",")).join("\n");
  const csv = `${header}\n${body}`;
  const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `option_volume_${stamp}.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export function AnalyticsPage() {
  const actions = useRuntimeActions();
  const [tab, setTab] = useState<AnalyticsTab>("live_lb");
  const [side, setSide] = useState<LeaderboardSide>("gainers");
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [overtakes, setOvertakes] = useState<Record<string, unknown>[]>([]);
  const [volumeOvertakes, setVolumeOvertakes] = useState<Record<string, unknown>[]>([]);
  const [optionVolume, setOptionVolume] = useState<Record<string, unknown>[]>([]);
  const [loading, setLoading] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  // Use ref to hold data so auto-refresh doesn't cause full re-mount
  const dataRef = useRef(data);
  dataRef.current = data;
  // "Loaded once" flags — the spinner (which unmounts the whole panel) may
  // only ever show on the FIRST load of a tab. Gating on data length was a
  // bug: with 0 rows every poll re-triggered loading and remounted the
  // container every 2s. Fingerprints skip setState entirely when the
  // payload hasn't changed, so only real value changes re-render.
  const ovLoadedRef = useRef(false);
  const ovFpRef = useRef("");
  const voLoadedRef = useRef(false);
  const voFpRef = useRef("");

  const loadLiveLeaderboard = useCallback(async () => {
    // Only show loading spinner on first load, not on refresh
    if (!dataRef.current) setLoading(true);
    try {
      const md = await actions.getMarketData();
      if (md) {
        setData(md);
        const lu = md.last_updated as string | undefined;
        setLastUpdated(lu ?? new Date().toLocaleTimeString("en-IN", { hour12: false }));
      }
    } catch { /* ignore */ }
    setLoading(false);
  }, [actions]);

  const loadSnapshot = useCallback(async (name: string) => {
    setLoading(true);
    try {
      const result = await actions.getSnapshotData(name);
      setData(result);
      if (result) {
        const lu = result.last_updated as string | undefined;
        setLastUpdated(lu ?? null);
      }
    } catch { setData(null); }
    setLoading(false);
  }, [actions]);

  const loadOvertakes = useCallback(async () => {
    setLoading(true);
    try {
      const result = await actions.getOvertakeLogs();
      setOvertakes(result ?? []);
    } catch { setOvertakes([]); }
    setLoading(false);
  }, [actions]);

  const loadVolumeOvertakes = useCallback(async () => {
    if (!voLoadedRef.current) setLoading(true);
    try {
      const result = await actions.getVolumeOvertakeLogs();
      const rows = result ?? [];
      const fp = JSON.stringify(rows);
      if (fp !== voFpRef.current) {
        voFpRef.current = fp;
        setVolumeOvertakes(rows);
      }
    } catch { /* keep previous data */ }
    if (!voLoadedRef.current) {
      voLoadedRef.current = true;
      setLoading(false);
    }
  }, [actions]);

  const loadOptionVolume = useCallback(async () => {
    // Spinner only on the FIRST load of the tab; polls update values in place
    // and skip setState entirely when the payload is unchanged.
    if (!ovLoadedRef.current) setLoading(true);
    try {
      const result = await actions.getOptionVolume();
      const rows = result?.rows ?? [];
      const fp = JSON.stringify(rows);
      if (fp !== ovFpRef.current) {
        ovFpRef.current = fp;
        setOptionVolume(rows);
        const lu = result?.last_updated as string | undefined;
        setLastUpdated(lu ?? new Date().toLocaleTimeString("en-IN", { hour12: false }));
      }
    } catch { /* keep previous data */ }
    if (!ovLoadedRef.current) {
      ovLoadedRef.current = true;
      setLoading(false);
    }
  }, [actions]);

  useEffect(() => {
    setData(null);
    setOvertakes([]);
    setVolumeOvertakes([]);
    setOptionVolume([]);
    setLastUpdated(null);
    ovLoadedRef.current = false;
    ovFpRef.current = "";
    voLoadedRef.current = false;
    voFpRef.current = "";
    if (tab === "live_lb") void loadLiveLeaderboard();
    else if (tab === "overtakes") void loadOvertakes();
    else if (tab === "volume_overtakes") void loadVolumeOvertakes();
    else if (tab === "option_volume") void loadOptionVolume();
    else void loadSnapshot(SNAPSHOT_MAP[tab] ?? tab);
  }, [tab, loadLiveLeaderboard, loadSnapshot, loadOvertakes, loadVolumeOvertakes, loadOptionVolume]);

  // Auto-refresh live leaderboard every 2s — data-only update, no remount
  useEffect(() => {
    if (tab !== "live_lb") return;
    const interval = setInterval(() => void loadLiveLeaderboard(), 2000);
    return () => clearInterval(interval);
  }, [tab, loadLiveLeaderboard]);

  // Auto-refresh option volume every 2s while the tab is open
  useEffect(() => {
    if (tab !== "option_volume") return;
    const interval = setInterval(() => void loadOptionVolume(), 2000);
    return () => clearInterval(interval);
  }, [tab, loadOptionVolume]);

  // Auto-refresh volume overtakes every 5s while the tab is open
  useEffect(() => {
    if (tab !== "volume_overtakes") return;
    const interval = setInterval(() => void loadVolumeOvertakes(), 5000);
    return () => clearInterval(interval);
  }, [tab, loadVolumeOvertakes]);

  const leaderboard = data as Record<string, unknown> | null;
  const gainers = (leaderboard?.leaderboard as Record<string, unknown>)?.top_gainers as Record<string, unknown>[] ??
                  (leaderboard?.top_gainers as Record<string, unknown>[]) ?? [];
  const losers = (leaderboard?.leaderboard as Record<string, unknown>)?.top_losers as Record<string, unknown>[] ??
                 (leaderboard?.top_losers as Record<string, unknown>[]) ?? [];

  const activeList = side === "gainers" ? gainers : losers;
  const activeCount = activeList.length;

  const isSnapshotTab = tab !== "live_lb" && tab !== "overtakes" && tab !== "volume_overtakes" && tab !== "option_volume";
  const snapshotEmpty = isSnapshotTab && !loading && (!data || (gainers.length === 0 && losers.length === 0));

  return (
    <div className="page-stack">
      <div className="tab-bar">
        {TABS.map((t) => (
          <button key={t.id} type="button" className={`tab-btn${tab === t.id ? " active" : ""}`} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>

      {loading && <p className="text-muted">Loading...</p>}

      {/* Snapshot not captured message */}
      {snapshotEmpty && (
        <section className="panel" style={{ padding: 40, textAlign: "center" }}>
          <span className="text-muted">Snapshot not yet captured</span>
        </section>
      )}

      {/* Leaderboard views (Live, Pre Market, Post Settlement, Market Open, EOD) */}
      {tab !== "overtakes" && tab !== "volume_overtakes" && tab !== "option_volume" && !loading && !snapshotEmpty && (
        <section className="panel">
          {/* Header: Toggle + count + timestamp */}
          <div className="panel-head" style={{ justifyContent: "space-between" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              {/* Segmented toggle */}
              <div style={{
                display: "inline-flex",
                borderRadius: 8,
                padding: 3,
                background: "var(--bg-muted)",
                gap: 2,
              }}>
                {(["gainers", "losers"] as LeaderboardSide[]).map((s) => {
                  const isActive = side === s;
                  const accentColor = s === "gainers" ? "var(--success)" : "var(--danger)";
                  return (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setSide(s)}
                      style={{
                        padding: "7px 22px",
                        fontSize: 13,
                        fontWeight: 700,
                        border: "none",
                        borderRadius: 6,
                        cursor: "pointer",
                        letterSpacing: 0.3,
                        background: isActive ? accentColor : "transparent",
                        color: isActive ? "#fff" : "var(--muted)",
                        boxShadow: isActive ? `0 2px 8px ${accentColor}40` : "none",
                        transition: "all 0.2s ease",
                      }}
                    >
                      {s === "gainers" ? "▲ Gainers" : "▼ Losers"}
                    </button>
                  );
                })}
              </div>
              <span className="text-muted text-sm" style={{ fontWeight: 500 }}>{activeCount} stocks</span>
            </div>
            {lastUpdated && (
              <span className="text-muted text-xs">Last updated: {lastUpdated}</span>
            )}
          </div>

          {/* Single table */}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th style={{ width: 40 }}>#</th>
                  <th>Symbol</th>
                  <th>LTP</th>
                  <th>Prev Close</th>
                  <th>Volume</th>
                  <th>Change %</th>
                </tr>
              </thead>
              <tbody>
                {activeList.length === 0 ? (
                  <tr><td colSpan={6} style={{ textAlign: "center", padding: 32 }}><span className="text-muted">No data available</span></td></tr>
                ) : (
                  activeList.slice(0, 50).map((item, i) => (
                    <tr key={String(item.symbol ?? i)}>
                      <td className="text-muted">{(item.rank as number) ?? i + 1}</td>
                      <td style={{ fontWeight: 600 }}>{String(item.symbol ?? "-")}</td>
                      <td style={{ fontFamily: "var(--font-mono)" }}>{formatNum(item.ltp as number)}</td>
                      <td style={{ fontFamily: "var(--font-mono)", color: "var(--muted)" }}>{formatNum(item.prev_close as number)}</td>
                      <td style={{ fontFamily: "var(--font-mono)", color: "var(--muted)" }}>{formatVolume(item.volume as number)}</td>
                      <td className={pctClass(item.change_pct as number)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {formatPct(item.change_pct as number)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Option Volume — per-symbol CE/PE executed buy vs sell flow */}
      {tab === "option_volume" && !loading && (
        <section className="panel">
          <div className="panel-head" style={{ justifyContent: "space-between" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <h3>Option Volume</h3>
              <span className="text-muted text-sm" style={{ fontWeight: 500 }}>{optionVolume.length} symbols</span>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <button
                type="button"
                className="btn primary"
                disabled={optionVolume.length === 0}
                onClick={() => downloadOptionVolumeCsv(optionVolume)}
              >
                Download CSV
              </button>
              {lastUpdated && <span className="text-muted text-xs">Last updated: {lastUpdated}</span>}
            </div>
          </div>
          <div className="text-muted text-xs" style={{ padding: "0 0 8px" }}>
            Session-cumulative executed volume classified by aggressor (quote rule). Delta = Buy − Sell.
            ND = CEΔ − PEΔ · DV = ΔND/Δt · DA = ΔDV/Δt · FR = bullish flow ÷ bearish flow (&gt;1 bullish).
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>CE Buy Vol</th>
                  <th>CE Sell Vol</th>
                  <th>CE Delta</th>
                  <th>PE Buy Vol</th>
                  <th>PE Sell Vol</th>
                  <th>PE Delta</th>
                  <th>Net Delta</th>
                  <th>DV /s</th>
                  <th>DA /s²</th>
                  <th>Flow Ratio</th>
                </tr>
              </thead>
              <tbody>
                {optionVolume.length === 0 ? (
                  <tr><td colSpan={11} style={{ textAlign: "center", padding: 32 }}>
                    <span className="text-muted">No option volume yet (accumulates during market hours)</span>
                  </td></tr>
                ) : (
                  optionVolume.map((row, i) => (
                    <tr key={String(row.symbol ?? i)}>
                      <td style={{ fontWeight: 600 }}>{String(row.symbol ?? "-")}</td>
                      <td style={{ fontFamily: "var(--font-mono)" }}>{formatVolCell(row.ce_buy_volume as number)}</td>
                      <td style={{ fontFamily: "var(--font-mono)" }}>{formatVolCell(row.ce_sell_volume as number)}</td>
                      <td className={pctClass(row.ce_delta as number)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {formatDelta(row.ce_delta as number)}
                      </td>
                      <td style={{ fontFamily: "var(--font-mono)" }}>{formatVolCell(row.pe_buy_volume as number)}</td>
                      <td style={{ fontFamily: "var(--font-mono)" }}>{formatVolCell(row.pe_sell_volume as number)}</td>
                      <td className={pctClass(row.pe_delta as number)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {formatDelta(row.pe_delta as number)}
                      </td>
                      <td className={pctClass(row.nd as number)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {formatDelta(row.nd as number)}
                      </td>
                      <td className={pctClass(row.dv as number)} style={{ fontFamily: "var(--font-mono)" }}>
                        {formatRate(row.dv)}
                      </td>
                      <td className={pctClass(row.da as number)} style={{ fontFamily: "var(--font-mono)" }}>
                        {formatRate(row.da)}
                      </td>
                      <td className={frClass(row.fr)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {formatFr(row.fr)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Overtake Logs */}
      {tab === "overtakes" && !loading && (
        <section className="panel">
          <div className="panel-head">
            <h3>Overtake Events</h3>
            <span className="text-muted text-xs">{overtakes.length} events</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Time (IST)</th>
                  <th>Symbol</th>
                  <th>Category</th>
                  <th>Prev Rank</th>
                  <th>New Rank</th>
                  <th>Change %</th>
                </tr>
              </thead>
              <tbody>
                {overtakes.length === 0 ? (
                  <tr><td colSpan={6} style={{ textAlign: "center", padding: 24 }}><span className="text-muted">No overtake events recorded</span></td></tr>
                ) : (
                  overtakes.map((evt, i) => (
                    <tr key={i}>
                      <td className="text-mono text-xs">{formatOvertakeTime(evt.timestamp_ist ?? evt.timestamp)}</td>
                      <td style={{ fontWeight: 600 }}>{String(evt.symbol ?? "-")}</td>
                      <td>
                        <span className={`badge ${String(evt.category) === "GAINER" ? "green" : "red"}`}>
                          {String(evt.category ?? "-")}
                        </span>
                      </td>
                      <td>{String(evt.prev_rank ?? "-")}</td>
                      <td>{displayOvertakeNewRank(evt)}</td>
                      <td className={pctClass(evt.change_pct as number)}>
                        {evt.change_pct !== undefined ? formatPct(evt.change_pct as number) : "-"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Volume Overtake Logs — rank-1 changes on the Flow-Ratio leaderboard */}
      {tab === "volume_overtakes" && !loading && (
        <section className="panel">
          <div className="panel-head">
            <h3>Volume Overtake Events</h3>
            <span className="text-muted text-xs">{volumeOvertakes.length} events</span>
          </div>
          <div className="text-muted text-xs" style={{ padding: "0 0 8px" }}>
            A stock overtakes when it takes rank 1 on the Flow-Ratio leaderboard
            (BULLISH = highest FR, BEARISH = lowest FR). FR = bullish flow ÷ bearish flow.
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Time (IST)</th>
                  <th>Symbol</th>
                  <th>Category</th>
                  <th>Prev Rank</th>
                  <th>New Rank</th>
                  <th>Prev FR</th>
                  <th>Curr FR</th>
                  <th>Overtaken</th>
                  <th>Net Delta</th>
                  <th>DV /s</th>
                  <th>DA /s²</th>
                </tr>
              </thead>
              <tbody>
                {volumeOvertakes.length === 0 ? (
                  <tr><td colSpan={11} style={{ textAlign: "center", padding: 24 }}><span className="text-muted">No volume overtake events recorded</span></td></tr>
                ) : (
                  volumeOvertakes.map((evt, i) => (
                    <tr key={i}>
                      <td className="text-mono text-xs">{formatOvertakeTime(evt.timestamp_ist ?? evt.timestamp)}</td>
                      <td style={{ fontWeight: 600 }}>{String(evt.symbol ?? "-")}</td>
                      <td>
                        <span className={`badge ${String(evt.category) === "BULLISH" ? "green" : "red"}`}>
                          {String(evt.category ?? "-")}
                        </span>
                      </td>
                      <td>{String(evt.old_rank ?? "-")}</td>
                      <td>{String(evt.new_rank ?? "-")}</td>
                      <td style={{ fontFamily: "var(--font-mono)" }}>{formatFr(evt.prev_fr)}</td>
                      <td className={frClass(evt.curr_fr)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {formatFr(evt.curr_fr)}
                      </td>
                      <td>
                        {String(evt.previous_rank_1 ?? "-")}
                        <span className="text-muted text-xs"> ({formatFr(evt.previous_rank_1_fr)})</span>
                      </td>
                      <td className={pctClass(evt.nd as number)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {formatDelta(evt.nd as number)}
                      </td>
                      <td className={pctClass(evt.dv as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatRate(evt.dv)}</td>
                      <td className={pctClass(evt.da as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatRate(evt.da)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
