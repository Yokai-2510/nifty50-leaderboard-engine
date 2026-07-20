import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";
import type { PositionRecord } from "../types";
import { DetailPanel, SymbolCell } from "./TradesPage";
import { useSort, SortTh } from "../sorting";

type ReportTab = "overview" | "trades" | "signals" | "strategy";

const REPORT_TABS: { id: ReportTab; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "trades", label: "Trades Detail" },
  { id: "signals", label: "Signals Log" },
  { id: "strategy", label: "By Strategy" },
];

/* -- Trades Detail columns ------------------------------------- */
const TRADE_COLUMNS = [
  { key: "symbol", label: "Symbol" },
  { key: "strategy", label: "Strategy" },
  { key: "category", label: "Category" },
  { key: "option_type", label: "Type" },
  { key: "strike", label: "Strike" },
  { key: "direction", label: "Direction" },
  { key: "entry_price", label: "Entry" },
  { key: "exit_price", label: "Exit" },
  { key: "quantity", label: "Qty" },
  { key: "entry_amount", label: "Entry Amt" },
  { key: "exit_amount", label: "Exit Amt" },
  { key: "entry_time", label: "Entry Time" },
  { key: "exit_time", label: "Exit Time" },
  { key: "pnl", label: "PnL" },
  { key: "pnl_pct", label: "PnL %" },
  { key: "trigger", label: "Trigger" },
  { key: "outcome", label: "Outcome" },
  { key: "hold_time", label: "Hold Time" },
];

/* -- Signals columns ------------------------------------------- */
const SIGNAL_COLUMNS = [
  { key: "time", label: "Time" },
  { key: "strategy", label: "Strategy" },
  { key: "symbol", label: "Symbol" },
  { key: "category", label: "Category" },
  { key: "direction", label: "Direction" },
  { key: "filters_result", label: "Filters Result" },
  { key: "status", label: "Status" },
];

const TODAY_REPORT_NOTICE =
  "Reports will populate after the first closed trade. Full end-of-day report is available after market close (post 15:30 IST). For live open positions, refer to Trades.";

function formatRupee(value: number | undefined): string {
  if (value === undefined || value === null || !Number.isFinite(value)) return "-";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(value);
}

function formatReportTime(value: unknown): string {
  if (value === undefined || value === null || value === "") return "-";
  const text = String(value);
  const originalMatch = text.match(/T?(\d{2}:\d{2}:\d{2})(\.\d{1,3})?/);
  if (originalMatch) {
    return `${originalMatch[1]}${originalMatch[2] ?? ""}`;
  }
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  const ss = String(date.getSeconds()).padStart(2, "0");
  const ms = String(date.getMilliseconds()).padStart(3, "0");
  return `${hh}:${mm}:${ss}.${ms}`;
}

function pnlClass(v: number | undefined): string {
  if (!v) return "";
  return v >= 0 ? "text-success" : "text-danger";
}

function todayDateStr(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/* -- Map a full position record to the Trades Detail row fields -- */
function tradeRowFields(pos: PositionRecord): Record<string, unknown> {
  const inst = pos.instrument_details ?? {};
  const ent  = pos.entry_details ?? {};
  const ext  = pos.exit_details ?? {};
  const stat = pos.position_stats ?? {};
  const pd   = pos.position_details ?? {};
  return {
    symbol:      inst.symbol ?? inst.trading_symbol ?? "",
    strategy:    pd.strategy_id ?? "",
    category:    pd.category ?? "",
    option_type: inst.option_type ?? "",
    strike:      inst.strike ?? 0,
    direction:   pd.direction ?? "",
    entry_price:  Number(ent.filled_price ?? 0),
    exit_price:   Number(ext.filled_price ?? 0),
    // Rupee value of each leg: fill price × quantity (capital in / proceeds out).
    entry_amount: Number(ent.filled_price ?? 0) * Number(inst.quantity ?? 0),
    exit_amount:  Number(ext.filled_price ?? 0) * Number(inst.quantity ?? 0),
    entry_time:   ent.fill_time_ist ?? "",
    exit_time:    ext.fill_time_ist ?? "",
    quantity:     Number(inst.quantity ?? 0),
    pnl:         Number(stat.final_pnl ?? stat.pnl ?? 0),
    pnl_pct:     Number(stat.final_pnl_pct ?? stat.pnl_pct ?? 0),
    trigger:     ext.trigger ?? "",
    outcome:     pd.outcome ?? "",
    hold_time:   `${Number(stat.holding_time_seconds ?? 0).toFixed(0)}s`,
  };
}

/* -- Overview Panel -------------------------------------------- */
function OverviewPanel({ overview }: { overview: Record<string, unknown> | null }) {
  if (!overview) return <p className="text-muted" style={{ padding: 32, textAlign: "center" }}>No data for this date</p>;

  const totalPnl = Number(overview.total_pnl ?? 0);
  const wins = Number(overview.wins ?? 0);
  const losses = Number(overview.losses ?? 0);
  const winRate = Number(overview.win_rate ?? 0);
  const avgWin = Number(overview.avg_win ?? 0);
  const avgLoss = Number(overview.avg_loss ?? 0);
  const totalTrades = Number(overview.total_trades ?? 0);
  const avgHold = Number(overview.avg_hold_seconds ?? 0);
  const sigAccepted = Number(overview.signals_accepted ?? 0);
  const sigRejected = Number(overview.signals_rejected ?? 0);
  const sigTotal = Number(overview.signals_total ?? 0);
  const best = overview.best_trade as { symbol: string; pnl: number } | null;
  const worst = overview.worst_trade as { symbol: string; pnl: number } | null;
  const totalBuyAmount = Number(overview.total_buy_amount ?? 0);
  const totalSellAmount = Number(overview.total_sell_amount ?? 0);

  const formatHold = (s: number) => {
    if (s < 60) return `${s.toFixed(0)}s`;
    return `${(s / 60).toFixed(1)}m`;
  };

  const cards: { label: string; value: ReactNode; className?: string }[] = [
    { label: "Total PnL", value: formatRupee(totalPnl), className: pnlClass(totalPnl) },
    { label: "Total Trades", value: String(totalTrades) },
    { label: "Win Rate", value: `${winRate}%`, className: winRate >= 50 ? "text-success" : winRate > 0 ? "text-danger" : "" },
    { label: "Wins / Losses", value: `${wins} / ${losses}` },
    { label: "Total Buy Amount", value: formatRupee(totalBuyAmount) },
    { label: "Total Sell Amount", value: formatRupee(totalSellAmount) },
    { label: "Avg Win", value: formatRupee(avgWin), className: "text-success" },
    { label: "Avg Loss", value: formatRupee(avgLoss), className: "text-danger" },
    { label: "Best Trade", value: best ? `${best.symbol} ${formatRupee(best.pnl)}` : "-", className: "text-success" },
    { label: "Worst Trade", value: worst ? `${worst.symbol} ${formatRupee(worst.pnl)}` : "-", className: "text-danger" },
    { label: "Avg Hold Time", value: formatHold(avgHold) },
    { label: "Signals Accepted", value: String(sigAccepted) },
    { label: "Signals Rejected", value: String(sigRejected) },
    { label: "Signals Total", value: String(sigTotal) },
  ];

  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))", gap: 12, padding: "8px 0" }}>
      {cards.map((c) => (
        <div key={c.label} className="panel" style={{ padding: "16px 20px" }}>
          <span className="text-muted text-xs" style={{ display: "block", marginBottom: 4 }}>{c.label}</span>
          <span className={c.className ?? ""} style={{ fontSize: 18, fontWeight: 700, fontFamily: "var(--font-mono)" }}>
            {c.value}
          </span>
        </div>
      ))}
    </div>
  );
}

function renderCellValue(col: { key: string }, row: Record<string, unknown>): ReactNode {
  const val = row[col.key];
  const isPnl = col.key.includes("pnl") || col.key.includes("profit") || col.key.includes("loss");
  const isNum = typeof val === "number";

  if (col.key === "entry_time" || col.key === "exit_time") {
    return <span className="text-mono text-xs">{formatReportTime(val)}</span>;
  }
  // Rupee leg values: capital deployed on entry / proceeds received on exit.
  if (col.key === "entry_amount" || col.key === "exit_amount") {
    const v = Number(val ?? 0);
    return (
      <span style={{ fontFamily: "var(--font-mono)", fontWeight: 600 }}>
        {v > 0 ? formatRupee(v) : "-"}
      </span>
    );
  }
  if (col.key === "status") {
    const s = String(val ?? "-");
    const isPass = s.toUpperCase() === "PASSED" || s.toUpperCase() === "ACCEPTED";
    return <span className={`badge ${isPass ? "green" : "red"}`}>{s}</span>;
  }
  if (col.key === "strategy") {
    const s = String(val ?? "");
    if (!s) return "—";
    const label = s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
    return <span className="badge blue" style={{ fontSize: 10 }}>{label}</span>;
  }
  if (col.key === "pnl_pct" && isNum) {
    const v = val as number;
    return <span className={pnlClass(v)} style={{ fontFamily: "var(--font-mono)" }}>{`${v >= 0 ? "+" : ""}${v.toFixed(2)}%`}</span>;
  }
  if (isPnl && isNum) {
    return <span className={pnlClass(val as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatRupee(val as number)}</span>;
  }
  if (isNum) {
    return <span style={{ fontFamily: "var(--font-mono)" }}>{(val as number).toFixed(2)}</span>;
  }
  return String(val ?? "-");
}

export function ReportsPage() {
  const actions = useRuntimeActions();
  const [dates, setDates] = useState<string[]>([]);
  const [selectedDate, setSelectedDate] = useState("");
  const [tab, setTab] = useState<ReportTab>("overview");
  const [signals, setSignals] = useState<Record<string, unknown>[]>([]);
  const [trades, setTrades] = useState<PositionRecord[]>([]);
  // Header-click sorting for the two data tables.
  const tradesSort = useSort(trades, (p, k) => (tradeRowFields(p) as Record<string, unknown>)[k]);
  const [overview, setOverview] = useState<Record<string, unknown> | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingDates, setLoadingDates] = useState(true);
  const today = todayDateStr();
  const isTodaySelected = selectedDate === today;

  useEffect(() => {
    let cancelled = false;
    setLoadingDates(true);
    actions.getReportDates().then((d) => {
      if (cancelled) return;
      const nextDates = Array.from(new Set([today, ...d])).sort((a, b) => b.localeCompare(a));
      setDates(nextDates);
      setSelectedDate((prev) => prev || nextDates[0] || today);
      setLoadingDates(false);
    }).catch(() => {
      if (!cancelled) setLoadingDates(false);
    });
    return () => { cancelled = true; };
  }, [actions, today]);

  // Reports are always sourced from the per-date disk endpoints, so they stay
  // consistent regardless of volatile in-memory state. Trades Detail uses the
  // full position records (nested schema) so each row can expand to show the
  // complete trade breakdown, same as Closed Trades on the Trades page.
  const loadData = useCallback(async () => {
    if (!selectedDate) return;
    setLoading(true);
    setExpandedId(null);
    try {
      if (tab === "overview") {
        const result = await actions.getReportOverview(selectedDate);
        setOverview(result);
      } else if (tab === "trades" || tab === "strategy") {
        const result = await actions.getReportPositionsFull(selectedDate);
        setTrades(result);
        setOverview(null);
      } else {
        const result = await actions.getReportSignals(selectedDate);
        setSignals(result);
        setOverview(null);
      }
    } catch {
      setTrades([]);
      setSignals([]);
      setOverview(null);
    } finally {
      setLoading(false);
    }
  }, [actions, selectedDate, tab]);

  useEffect(() => {
    if (selectedDate) void loadData();
  }, [selectedDate, tab, loadData]);

  const downloadUrl = selectedDate ? actions.getReportDownloadUrl(selectedDate) : "";
  const recordCount = tab === "trades" ? trades.length : tab === "signals" ? signals.length : 0;
  const tableEmpty = tab === "trades" ? trades.length === 0 : signals.length === 0;
  const overviewEmpty = !overview || Number(overview.total_trades ?? 0) === 0;
  const showTodayClosedNotice =
    isTodaySelected && tab !== "signals" &&
    (tab === "overview" ? overviewEmpty : tableEmpty);

  const emptyMessage = showTodayClosedNotice
    ? TODAY_REPORT_NOTICE
    : selectedDate
      ? "No data for this date"
      : "Select a date to view reports";

  /* -- Trades Detail summary (totals row) ---------------------- */
  const tradeSummary = (() => {
    if (tab !== "trades" || trades.length === 0) return null;
    let totalPnl = 0, wins = 0, losses = 0;
    for (const pos of trades) {
      const pnl = Number(pos.position_stats?.final_pnl ?? pos.position_stats?.pnl ?? 0);
      totalPnl += pnl;
      if (pnl >= 0) wins++; else losses++;
    }
    const total = wins + losses;
    const winRate = total > 0 ? ((wins / total) * 100).toFixed(1) : "0";
    return { totalPnl, wins, losses, total, winRate };
  })();

  return (
    <div className="page-stack">
      {/* Date selector + Download */}
      <div className="filters" style={{ justifyContent: "flex-start", alignItems: "center" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="text-muted text-sm" style={{ whiteSpace: "nowrap" }}>Date:</span>
          {loadingDates ? (
            <span className="text-muted text-sm">Loading...</span>
          ) : dates.length > 0 ? (
            <select value={selectedDate} onChange={(e) => setSelectedDate(e.target.value)} style={{ width: 180 }}>
              {dates.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          ) : (
            <input type="date" value={selectedDate} onChange={(e) => setSelectedDate(e.target.value)} style={{ width: 180 }} />
          )}
        </div>
        {downloadUrl && (
          <a href={downloadUrl} target="_blank" rel="noopener noreferrer" className="btn primary"
            style={{ textDecoration: "none", padding: "8px 20px", fontSize: 13, fontWeight: 600 }}>
            Download Excel
          </a>
        )}
      </div>

      {/* Tabs */}
      <div className="tab-bar">
        {REPORT_TABS.map((t) => (
          <button key={t.id} type="button" className={`tab-btn${tab === t.id ? " active" : ""}`} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>

      {loading && <p className="text-muted">Loading report data...</p>}

      {/* Overview Tab */}
      {!loading && tab === "overview" && (
        <section className="panel">
          <div className="panel-head">
            <h3>Day Overview</h3>
            <span className="text-muted text-xs">{selectedDate}</span>
          </div>
          {showTodayClosedNotice ? (
            <p className="text-muted" style={{ padding: 32, textAlign: "center" }}>{TODAY_REPORT_NOTICE}</p>
          ) : (
            <OverviewPanel overview={overview} />
          )}
        </section>
      )}

      {/* Trades Detail Tab — expandable rows */}
      {!loading && tab === "trades" && (
        <section className="panel">
          <div className="panel-head">
            <h3>Trades Detail</h3>
            <span className="text-muted text-xs">{recordCount} records</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 600 }}>
            <table>
              <thead>
                <tr>
                  {TRADE_COLUMNS.map((col) => (
                    <SortTh key={col.key} id={col.key} sort={tradesSort} style={{ textTransform: "capitalize" }}>{col.label}</SortTh>
                  ))}
                  <th style={{ width: 32 }}></th>
                </tr>
              </thead>
              <tbody>
                {trades.length === 0 ? (
                  <tr>
                    <td colSpan={TRADE_COLUMNS.length + 1} style={{ textAlign: "center", padding: 32 }}>
                      <span className="text-muted">{emptyMessage}</span>
                    </td>
                  </tr>
                ) : (
                  tradesSort.rows.map((pos, i) => {
                    const row = tradeRowFields(pos);
                    const id = String(pos.position_details?.id ?? `trade-${i}`);
                    const isExpanded = expandedId === id;
                    return [
                      <tr key={id}>
                        {TRADE_COLUMNS.map((col) => (
                          <td key={col.key}>
                            {col.key === "symbol"
                              ? <SymbolCell pos={pos} />
                              : renderCellValue(col, row)}
                          </td>
                        ))}
                        <td>
                          <button type="button" className="btn ghost mini"
                            title={isExpanded ? "Collapse" : "Expand details"}
                            onClick={() => setExpandedId(isExpanded ? null : id)}>
                            {isExpanded ? "▼" : "▶"}
                          </button>
                        </td>
                      </tr>,
                      isExpanded ? (
                        <tr key={`${id}-detail`}>
                          <td colSpan={TRADE_COLUMNS.length + 1} style={{ padding: 0 }}>
                            <DetailPanel pos={pos} />
                          </td>
                        </tr>
                      ) : null,
                    ];
                  })
                )}
                {tradeSummary && (
                  <tr style={{ borderTop: "2px solid var(--border)", fontWeight: 700 }}>
                    <td colSpan={Math.max(TRADE_COLUMNS.length - 5, 1)} style={{ textAlign: "right" }}>Totals:</td>
                    <td className={pnlClass(tradeSummary.totalPnl)} style={{ fontFamily: "var(--font-mono)" }}>
                      {formatRupee(tradeSummary.totalPnl)}
                    </td>
                    <td colSpan={2}></td>
                    <td className="text-muted text-xs">W/L: {tradeSummary.wins}/{tradeSummary.losses} ({tradeSummary.winRate}%)</td>
                    <td className="text-muted text-xs">{tradeSummary.total} trades</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Signals Log Tab */}
      {!loading && tab === "signals" && (
        <section className="panel">
          <div className="panel-head">
            <h3>Signals Log</h3>
            <span className="text-muted text-xs">{recordCount} records</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 600 }}>
            <table>
              <thead>
                <tr>
                  {SIGNAL_COLUMNS.map((col) => (
                    <th key={col.key} style={{ textTransform: "capitalize" }}>{col.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {signals.length === 0 ? (
                  <tr>
                    <td colSpan={SIGNAL_COLUMNS.length} style={{ textAlign: "center", padding: 32 }}>
                      <span className="text-muted">{selectedDate ? "No data for this date" : "Select a date to view reports"}</span>
                    </td>
                  </tr>
                ) : (
                  signals.map((row, i) => (
                    <tr key={i}>
                      {SIGNAL_COLUMNS.map((col) => (
                        <td key={col.key}>{renderCellValue(col, row)}</td>
                      ))}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!loading && tab === "strategy" && <StrategyBreakdown trades={trades} />}
    </div>
  );
}

/* -- By-Strategy breakdown for the selected date --------------- */
function StrategyBreakdown({ trades }: { trades: PositionRecord[] }) {
  const stratLabels: Record<string, string> = {
    bootstrap: "Bootstrap Orders",
    leaderboard_overtake: "TG/TL Leaderboard Overtake",
    volume_overtake: "Volume Ratio Overtake",   // retired — kept for historical trades
    nd_threshold: "Net Delta Threshold",
    triad: "TRIAD Flow-Structure",
    odc: "Opening Drive Capture",
  };
  const groups: Record<string, { trades: number; wins: number; losses: number; pnl: number }> = {};
  for (const p of trades) {
    const sid = String(p.position_details?.strategy_id ?? "unknown");
    const pnl = Number(p.position_stats?.final_pnl ?? p.position_stats?.pnl ?? 0);
    const g = groups[sid] ?? (groups[sid] = { trades: 0, wins: 0, losses: 0, pnl: 0 });
    g.trades += 1; g.pnl += pnl;
    const outcome = String(p.position_details?.outcome ?? "").toUpperCase();
    if (outcome === "WIN" || (!outcome && pnl > 0)) g.wins += 1;
    else if (outcome === "LOSS" || (!outcome && pnl < 0)) g.losses += 1;
  }
  const rows = Object.entries(groups).sort((a, b) => b[1].pnl - a[1].pnl);
  return (
    <section className="panel">
      <div className="panel-head"><h3>Performance by Strategy</h3><span className="text-muted text-xs">{trades.length} closed trades</span></div>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Strategy</th><th>Trades</th><th>Wins</th><th>Losses</th><th>Win Rate</th><th>Net P&amp;L</th><th>Avg / Trade</th></tr></thead>
          <tbody>
            {rows.length === 0 ? (
              <tr><td colSpan={7} style={{ textAlign: "center", padding: 32 }}><span className="text-muted">No closed trades for this date</span></td></tr>
            ) : rows.map(([sid, g]) => {
              const wr = g.trades ? (g.wins / g.trades) * 100 : 0;
              return (
                <tr key={sid}>
                  <td><span className="badge blue" style={{ fontSize: 10 }}>{stratLabels[sid] ?? sid}</span></td>
                  <td className="mono">{g.trades}</td>
                  <td className="mono text-success">{g.wins}</td>
                  <td className="mono text-danger">{g.losses}</td>
                  <td className={`mono ${wr >= 50 ? "text-success" : "text-warning"}`}>{wr.toFixed(1)}%</td>
                  <td className={`mono ${pnlClass(g.pnl)}`} style={{ fontWeight: 700 }}>{formatRupee(g.pnl)}</td>
                  <td className={`mono ${pnlClass(g.pnl / (g.trades || 1))}`}>{formatRupee(g.pnl / (g.trades || 1))}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
