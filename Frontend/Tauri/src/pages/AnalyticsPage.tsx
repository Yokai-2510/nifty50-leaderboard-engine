import { useCallback, useEffect, useRef, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";
import { useSort, SortTh } from "../sorting";

type AnalyticsTab = "live_lb" | "pre_market" | "post_settlement" | "market_open" | "eod" | "option_volume" | "overtakes" | "triad" | "odc";
type LeaderboardSide = "gainers" | "losers";

const TABS: { id: AnalyticsTab; label: string }[] = [
  { id: "live_lb", label: "Live Leaderboard" },
  { id: "pre_market", label: "Pre Market" },
  { id: "post_settlement", label: "Post Settlement" },
  { id: "market_open", label: "Market Open" },
  { id: "eod", label: "EOD" },
  { id: "option_volume", label: "Option Volume" },
  { id: "overtakes", label: "Overtake Logs" },
  { id: "triad", label: "TRIAD" },
  { id: "odc", label: "ODC" },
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
  const [triadRows, setTriadRows] = useState<Record<string, unknown>[]>([]);
  const [odcRows, setOdcRows] = useState<Record<string, unknown>[]>([]);
  const [odcSsos, setOdcSsos] = useState<number | null>(null);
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

  const loadOdc = useCallback(async () => {
    try {
      const result = await actions.getOdcScreener();
      setOdcRows(result?.rows ?? []);
      setOdcSsos(result?.ssos ?? null);
      setLastUpdated(new Date().toLocaleTimeString("en-IN", { hour12: false }));
    } catch { /* keep previous */ }
    setLoading(false);
  }, [actions]);

  const loadTriad = useCallback(async () => {
    if (!voLoadedRef.current) setLoading(true);
    try {
      const result = await actions.getTriadScreener();
      const rows = result?.rows ?? [];
      const fp = JSON.stringify(rows);
      if (fp !== voFpRef.current) {
        voFpRef.current = fp;
        setTriadRows(rows);
        setLastUpdated(new Date().toLocaleTimeString("en-IN", { hour12: false }));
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
    setTriadRows([]);
    setOptionVolume([]);
    setLastUpdated(null);
    ovLoadedRef.current = false;
    ovFpRef.current = "";
    voLoadedRef.current = false;
    voFpRef.current = "";
    if (tab === "live_lb") void loadLiveLeaderboard();
    else if (tab === "overtakes") void loadOvertakes();
    else if (tab === "triad") void loadTriad();
    else if (tab === "odc") { setLoading(true); void loadOdc(); }
    else if (tab === "option_volume") void loadOptionVolume();
    else void loadSnapshot(SNAPSHOT_MAP[tab] ?? tab);
  }, [tab, loadLiveLeaderboard, loadSnapshot, loadOvertakes, loadTriad, loadOdc, loadOptionVolume]);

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

  // Auto-refresh TRIAD sign table every 2s while the tab is open
  useEffect(() => {
    if (tab !== "triad") return;
    const interval = setInterval(() => void loadTriad(), 2000);
    return () => clearInterval(interval);
  }, [tab, loadTriad]);

  // ODC scans ~1s inside the entry window — poll fast while it is open
  useEffect(() => {
    if (tab !== "odc") return;
    const interval = setInterval(() => void loadOdc(), 1000);
    return () => clearInterval(interval);
  }, [tab, loadOdc]);

  const leaderboard = data as Record<string, unknown> | null;
  const gainers = (leaderboard?.leaderboard as Record<string, unknown>)?.top_gainers as Record<string, unknown>[] ??
                  (leaderboard?.top_gainers as Record<string, unknown>[]) ?? [];
  const losers = (leaderboard?.leaderboard as Record<string, unknown>)?.top_losers as Record<string, unknown>[] ??
                 (leaderboard?.top_losers as Record<string, unknown>[]) ?? [];

  const activeList = side === "gainers" ? gainers : losers;
  const activeCount = activeList.length;

  // Click-to-sort state for each data table (third click restores natural order).
  const lbSort    = useSort(activeList, (r, k) => (r as Record<string, unknown>)[k]);
  const ovSort    = useSort(optionVolume, (r, k) => (r as Record<string, unknown>)[k]);
  const triadSort = useSort(triadRows, (r, k) => (r as Record<string, unknown>)[k]);
  const odcSort   = useSort(odcRows,   (r, k) => (r as Record<string, unknown>)[k]);

  const isSnapshotTab = tab !== "live_lb" && tab !== "overtakes" && tab !== "triad" && tab !== "odc" && tab !== "option_volume";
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
      {tab !== "overtakes" && tab !== "triad" && tab !== "odc" && tab !== "option_volume" && !loading && !snapshotEmpty && (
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
                  <SortTh id="symbol" sort={lbSort}>Symbol</SortTh>
                  <SortTh id="ltp" sort={lbSort}>LTP</SortTh>
                  <SortTh id="prev_close" sort={lbSort}>Prev Close</SortTh>
                  <SortTh id="volume" sort={lbSort}>Volume</SortTh>
                  <SortTh id="change_pct" sort={lbSort}>Change %</SortTh>
                </tr>
              </thead>
              <tbody>
                {activeList.length === 0 ? (
                  <tr><td colSpan={6} style={{ textAlign: "center", padding: 32 }}><span className="text-muted">No data available</span></td></tr>
                ) : (
                  lbSort.rows.slice(0, 50).map((item, i) => (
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
                  <SortTh id="symbol" sort={ovSort}>Symbol</SortTh>
                  <SortTh id="ce_buy_volume" sort={ovSort}>CE Buy Vol</SortTh>
                  <SortTh id="ce_sell_volume" sort={ovSort}>CE Sell Vol</SortTh>
                  <SortTh id="ce_delta" sort={ovSort}>CE Delta</SortTh>
                  <SortTh id="pe_buy_volume" sort={ovSort}>PE Buy Vol</SortTh>
                  <SortTh id="pe_sell_volume" sort={ovSort}>PE Sell Vol</SortTh>
                  <SortTh id="pe_delta" sort={ovSort}>PE Delta</SortTh>
                  <SortTh id="nd" sort={ovSort}>Net Delta</SortTh>
                  <SortTh id="dv" sort={ovSort}>DV /s</SortTh>
                  <SortTh id="da" sort={ovSort}>DA /s²</SortTh>
                  <SortTh id="fr" sort={ovSort}>Flow Ratio</SortTh>
                </tr>
              </thead>
              <tbody>
                {optionVolume.length === 0 ? (
                  <tr><td colSpan={11} style={{ textAlign: "center", padding: 32 }}>
                    <span className="text-muted">No option volume yet (accumulates during market hours)</span>
                  </td></tr>
                ) : (
                  ovSort.rows.map((row, i) => (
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

      {/* ODC — live opening-drive scan (the table S6 locks from) */}
      {tab === "odc" && !loading && (
        <section className="panel">
          <div className="panel-head" style={{ justifyContent: "space-between" }}>
            <h3>ODC Screener — Opening Drive</h3>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              {odcSsos != null && <span className="text-muted text-xs">+{Number(odcSsos).toFixed(0)}s since open</span>}
              <span className="text-muted text-sm">{odcRows.length} stocks</span>
              {lastUpdated && <span className="text-muted text-xs">Last updated: {lastUpdated}</span>}
            </div>
          </div>
          <div className="text-muted text-xs" style={{ padding: "0 0 8px" }}>
            Populates only during the entry window after market open. A stock LOCKS when momentum quality
            (efficiency not below the field, displacement and flow above it) AND all three direction votes
            (spot drive · CE/PE premium divergence · aggressor flow) agree, held for the required consecutive scans.
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <SortTh id="symbol" sort={odcSort}>Symbol</SortTh>
                  <SortTh id="ret_pct" sort={odcSort}>Move %</SortTh>
                  <SortTh id="eff" sort={odcSort}>Efficiency</SortTh>
                  <SortTh id="eff_z" sort={odcSort}>Eff z</SortTh>
                  <SortTh id="ret_z" sort={odcSort}>Move z</SortTh>
                  <SortTh id="dv_z" sort={odcSort}>Flow z</SortTh>
                  <SortTh id="prem_div" sort={odcSort}>CE−PE Prem</SortTh>
                  <th>Votes</th>
                  <SortTh id="streak" sort={odcSort}>Streak</SortTh>
                  <SortTh id="q_score" sort={odcSort}>Q</SortTh>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
                {odcRows.length === 0 ? (
                  <tr><td colSpan={11} style={{ textAlign: "center", padding: 32 }}>
                    <span className="text-muted">No ODC scan yet — populates in the entry window after 09:15</span>
                  </td></tr>
                ) : (
                  odcSort.rows.map((r, i) => {
                    const dir = Number(r.direction ?? 0);
                    const votes = (r.votes as number[]) ?? [];
                    return (
                      <tr key={String(r.symbol ?? i)}>
                        <td style={{ fontWeight: 600 }}>{String(r.symbol ?? "-")}</td>
                        <td className={pctClass(r.ret_pct as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatPct(r.ret_pct as number)}</td>
                        <td style={{ fontFamily: "var(--font-mono)" }}>{r.eff != null ? Number(r.eff).toFixed(2) : "-"}</td>
                        <td className={pctClass(r.eff_z as number)} style={{ fontFamily: "var(--font-mono)" }}>{r.eff_z != null ? Number(r.eff_z).toFixed(2) : "-"}</td>
                        <td className={pctClass(r.ret_z as number)} style={{ fontFamily: "var(--font-mono)" }}>{r.ret_z != null ? Number(r.ret_z).toFixed(2) : "-"}</td>
                        <td className={pctClass(r.dv_z as number)} style={{ fontFamily: "var(--font-mono)" }}>{r.dv_z != null ? Number(r.dv_z).toFixed(2) : "-"}</td>
                        <td className={pctClass(r.prem_div as number)} style={{ fontFamily: "var(--font-mono)" }}>{r.prem_div != null ? Number(r.prem_div).toFixed(2) : "-"}</td>
                        <td className="text-mono text-xs">{votes.length === 3 ? votes.map((v) => (v > 0 ? "+" : v < 0 ? "−" : "0")).join(" ") : "-"}</td>
                        <td style={{ fontFamily: "var(--font-mono)" }}>{String(r.streak ?? 0)}</td>
                        <td style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>{r.q_score != null ? Number(r.q_score).toFixed(2) : "-"}</td>
                        <td>
                          {r.locked ? <span className={`badge ${dir > 0 ? "green" : "red"}`} style={{ fontSize: 10 }}>LOCK {dir > 0 ? "CE" : "PE"}</span>
                            : r.uncertainty ? <span className="badge yellow" style={{ fontSize: 10 }}>IV↑</span>
                            : dir !== 0 ? <span className="badge blue" style={{ fontSize: 10 }}>{dir > 0 ? "BULL" : "BEAR"}</span>
                            : <span className="text-muted text-xs">—</span>}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* TRIAD — live six-sign table, the exact snapshot the S5 strategy trades from */}
      {tab === "triad" && !loading && (
        <section className="panel">
          <div className="panel-head" style={{ justifyContent: "space-between" }}>
            <h3>TRIAD Screener</h3>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <span className="text-muted text-sm">{triadRows.length} stocks</span>
              {lastUpdated && <span className="text-muted text-xs">Last updated: {lastUpdated}</span>}
            </div>
          </div>
          <div className="text-muted text-xs" style={{ padding: "0 0 8px" }}>
            Six signs per stock — VWAP side · rank velocity · DV · DA · put-write floor · no call-write ceiling.
            CONFIRM = all six agree · TRAP = big ND crowd losing to price (fires when its DV cracks) · NOISE = mixed.
            Updated ~1s by the engine; this is exactly what the strategy sees.
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <SortTh id="rank" sort={triadSort}>#</SortTh>
                  <SortTh id="symbol" sort={triadSort}>Symbol</SortTh>
                  <SortTh id="change_pct" sort={triadSort}>Chg %</SortTh>
                  <SortTh id="spot" sort={triadSort}>Spot</SortTh>
                  <SortTh id="vwap" sort={triadSort}>VWAP</SortTh>
                  <SortTh id="rank_vel" sort={triadSort}>Rank Δ</SortTh>
                  <SortTh id="nd" sort={triadSort}>Net Delta</SortTh>
                  <SortTh id="dv" sort={triadSort}>DV /s</SortTh>
                  <SortTh id="da" sort={triadSort}>DA /s²</SortTh>
                  <SortTh id="eff_z" sort={triadSort}>Eff z</SortTh>
                  <SortTh id="q_score" sort={triadSort}>Q</SortTh>
                  <SortTh id="bull_signs" sort={triadSort}>Bull</SortTh>
                  <SortTh id="bear_signs" sort={triadSort}>Bear</SortTh>
                  <th>Walls</th>
                  <SortTh id="regime" sort={triadSort}>Regime</SortTh>
                </tr>
              </thead>
              <tbody>
                {triadRows.length === 0 ? (
                  <tr><td colSpan={15} style={{ textAlign: "center", padding: 32 }}>
                    <span className="text-muted">No TRIAD snapshot yet (published during market hours)</span>
                  </td></tr>
                ) : (
                  triadSort.rows.map((r, i) => {
                    const regime = String(r.regime ?? "NOISE");
                    const badge =
                      regime === "CONFIRM_BULL" ? "green" :
                      regime === "CONFIRM_BEAR" ? "red" :
                      regime.startsWith("TRAP") && regime.endsWith("FIRE") ? "yellow" :
                      regime.startsWith("TRAP") ? "blue" : "";
                    const spot = Number(r.spot ?? 0), vwap = Number(r.vwap ?? 0);
                    return (
                      <tr key={String(r.symbol ?? i)}>
                        <td className="text-muted">{String(r.rank ?? "-")}</td>
                        <td style={{ fontWeight: 600 }}>{String(r.symbol ?? "-")}</td>
                        <td className={pctClass(r.change_pct as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatPct(r.change_pct as number)}</td>
                        <td style={{ fontFamily: "var(--font-mono)" }} className={vwap > 0 ? (spot >= vwap ? "text-success" : "text-danger") : ""}>{formatNum(spot)}</td>
                        <td style={{ fontFamily: "var(--font-mono)", color: "var(--muted)" }}>{vwap > 0 ? formatNum(vwap) : "-"}</td>
                        <td className={pctClass(r.rank_vel as number)} style={{ fontFamily: "var(--font-mono)" }}>{Number(r.rank_vel ?? 0) > 0 ? `+${r.rank_vel}` : String(r.rank_vel ?? 0)}</td>
                        <td className={pctClass(r.nd as number)} style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>{formatDelta(r.nd as number)}</td>
                        <td className={pctClass(r.dv as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatRate(r.dv)}</td>
                        <td className={pctClass(r.da as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatRate(r.da)}</td>
                        <td className={pctClass(r.eff_z as number)} style={{ fontFamily: "var(--font-mono)" }}>{r.eff_z != null ? Number(r.eff_z).toFixed(2) : "-"}</td>
                        <td style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>{r.q_score != null ? Number(r.q_score).toFixed(2) : "-"}</td>
                        <td className="text-success" style={{ fontFamily: "var(--font-mono)", fontWeight: 700 }}>{String(r.bull_signs ?? 0)}/6</td>
                        <td className="text-danger" style={{ fontFamily: "var(--font-mono)", fontWeight: 700 }}>{String(r.bear_signs ?? 0)}/6</td>
                        <td className="text-xs">
                          {r.floor ? <span className="badge green" style={{ marginRight: 4 }}>FLOOR</span> : null}
                          {r.ceiling ? <span className="badge red" style={{ marginRight: 4 }}>CEIL</span> : null}
                          {r.uncertainty ? <span className="badge yellow" style={{ marginRight: 4 }}>IV↑</span> : null}
                          {(r.breach_bull || r.breach_bear) ? <span className="badge yellow" style={{ marginRight: 4 }}>BRK</span> : null}
                          {r.absorption ? <span className="badge red">ABS</span> : null}
                        </td>
                        <td>{badge ? <span className={`badge ${badge}`} style={{ fontSize: 10 }}>{regime.replace(/_/g, " ")}</span> : <span className="text-muted text-xs">NOISE</span>}</td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
