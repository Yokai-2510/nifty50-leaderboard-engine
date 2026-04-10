import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useRuntimeActions, useRuntimeState } from "../state/RuntimeContext";
import type { DaySummary, PositionRecord } from "../types";

type ReportTab = "overview" | "positions" | "trades" | "signals";

const REPORT_TABS: { id: ReportTab; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "positions", label: "Positions Summary" },
  { id: "trades", label: "Trades Detail" },
  { id: "signals", label: "Signals Log" },
];

/* -- Positions Summary columns --------------------------------- */
const POSITION_COLUMNS = [
  { key: "symbol", label: "Symbol" },
  { key: "option_type", label: "Type" },
  { key: "strike", label: "Strike" },
  { key: "entry_price", label: "Entry" },
  { key: "exit_price", label: "Exit" },
  { key: "entry_time", label: "Entry Time" },
  { key: "exit_time", label: "Exit Time" },
  { key: "pnl", label: "PnL" },
  { key: "pnl_pct", label: "PnL %" },
  { key: "trigger", label: "Trigger" },
  { key: "hold_time", label: "Hold Time" },
];

/* -- Trades Detail columns ------------------------------------- */
const TRADE_COLUMNS = [
  { key: "symbol", label: "Symbol" },
  { key: "category", label: "Category" },
  { key: "option_type", label: "Type" },
  { key: "strike", label: "Strike" },
  { key: "direction", label: "Direction" },
  { key: "entry_price", label: "Entry" },
  { key: "exit_price", label: "Exit" },
  { key: "entry_time", label: "Entry Time" },
  { key: "exit_time", label: "Exit Time" },
  { key: "quantity", label: "Qty" },
  { key: "pnl", label: "PnL" },
  { key: "pnl_pct", label: "PnL %" },
  { key: "trigger", label: "Trigger" },
  { key: "outcome", label: "Outcome" },
  { key: "hold_time", label: "Hold Time" },
];

/* -- Signals columns ------------------------------------------- */
const SIGNAL_COLUMNS = [
  { key: "time", label: "Time" },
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

function positionPnl(pos: PositionRecord): number {
  return Number(pos.position_stats?.final_pnl ?? pos.position_stats?.pnl ?? 0);
}

function positionPnlPct(pos: PositionRecord): number {
  return Number(pos.position_stats?.final_pnl_pct ?? pos.position_stats?.pnl_pct ?? 0);
}

function positionHoldSeconds(pos: PositionRecord): number {
  return Number(pos.position_stats?.holding_time_seconds ?? 0);
}

function inferOutcome(pos: PositionRecord): string {
  const explicit = String(pos.position_details?.outcome ?? "");
  if (explicit) return explicit;
  const pnl = positionPnl(pos);
  if (pnl > 0) return "WIN";
  if (pnl < 0) return "LOSS";
  return "BREAKEVEN";
}

function mapCurrentDayClosedPosition(pos: PositionRecord): Record<string, unknown> {
  const instrument = pos.instrument_details ?? {};
  const entry = pos.entry_details ?? {};
  const exit = pos.exit_details ?? {};
  const meta = pos.position_details ?? {};
  return {
    symbol: instrument.symbol ?? instrument.trading_symbol ?? "",
    option_type: instrument.option_type ?? "",
    strike: instrument.strike ?? 0,
    entry_price: entry.filled_price ?? 0,
    exit_price: exit.filled_price ?? 0,
    entry_time: entry.fill_time_ist ?? "",
    exit_time: exit.fill_time_ist ?? "",
    pnl: positionPnl(pos),
    pnl_pct: positionPnlPct(pos),
    trigger: exit.trigger ?? "",
    hold_time: `${positionHoldSeconds(pos).toFixed(0)}s`,
  };
}

function buildCurrentDayOverview(
  daySummary: DaySummary | null,
  closedPositions: PositionRecord[],
): Record<string, unknown> | null {
  const closedCount = Number(daySummary?.positions?.closed_count ?? closedPositions.length ?? 0);
  if (closedCount === 0) return null;

  const pnls = closedPositions.map(positionPnl);
  const wins = closedPositions.filter((pos) => inferOutcome(pos) === "WIN");
  const losses = closedPositions.filter((pos) => inferOutcome(pos) === "LOSS");
  const best = closedPositions.length > 0
    ? closedPositions.reduce((acc, pos) => (positionPnl(pos) > positionPnl(acc) ? pos : acc), closedPositions[0])
    : null;
  const worst = closedPositions.length > 0
    ? closedPositions.reduce((acc, pos) => (positionPnl(pos) < positionPnl(acc) ? pos : acc), closedPositions[0])
    : null;

  const totalBuyAmount = closedPositions.reduce((sum, pos) => {
    const qty = Number(pos.instrument_details?.quantity ?? 0);
    const entry = Number(pos.entry_details?.filled_price ?? 0);
    return sum + (entry * qty);
  }, 0);
  const totalSellAmount = closedPositions.reduce((sum, pos) => {
    const qty = Number(pos.instrument_details?.quantity ?? 0);
    const exit = Number(pos.exit_details?.filled_price ?? 0);
    return sum + (exit * qty);
  }, 0);

  return {
    total_pnl: Number(daySummary?.pnl?.realized ?? pnls.reduce((sum, pnl) => sum + pnl, 0)),
    total_trades: closedCount,
    wins: wins.length,
    losses: losses.length,
    win_rate: Number(daySummary?.stats?.win_rate ?? (closedCount > 0 ? ((wins.length / closedCount) * 100).toFixed(1) : 0)),
    avg_win: wins.length > 0 ? wins.reduce((sum, pos) => sum + positionPnl(pos), 0) / wins.length : 0,
    avg_loss: losses.length > 0 ? losses.reduce((sum, pos) => sum + positionPnl(pos), 0) / losses.length : 0,
    avg_hold_seconds: closedPositions.length > 0
      ? closedPositions.reduce((sum, pos) => sum + positionHoldSeconds(pos), 0) / closedPositions.length
      : Number(daySummary?.stats?.avg_holding_time_seconds ?? 0),
    signals_accepted: 0,
    signals_rejected: 0,
    signals_total: 0,
    best_trade: best ? { symbol: best.instrument_details?.symbol ?? "-", pnl: positionPnl(best) } : null,
    worst_trade: worst ? { symbol: worst.instrument_details?.symbol ?? "-", pnl: positionPnl(worst) } : null,
    total_buy_amount: totalBuyAmount,
    total_sell_amount: totalSellAmount,
  };
}

export function ReportsPage() {
  const actions = useRuntimeActions();
  const { daySummary, closedPositions } = useRuntimeState();
  const [dates, setDates] = useState<string[]>([]);
  const [selectedDate, setSelectedDate] = useState("");
  const [tab, setTab] = useState<ReportTab>("overview");
  const [data, setData] = useState<Record<string, unknown>[]>([]);
  const [overview, setOverview] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingDates, setLoadingDates] = useState(true);
  const today = todayDateStr();
  const isTodaySelected = selectedDate === today;
  const currentDayPositions = useMemo(
    () => closedPositions.map((pos) => mapCurrentDayClosedPosition(pos)),
    [closedPositions],
  );
  const currentDayOverview = useMemo(
    () => buildCurrentDayOverview(daySummary, closedPositions),
    [daySummary, closedPositions],
  );
  const currentDayClosedCount = Number(daySummary?.positions?.closed_count ?? currentDayPositions.length ?? 0);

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

  const loadData = useCallback(async () => {
    if (!selectedDate) return;
    setLoading(true);
    try {
      if (isTodaySelected) {
        if (tab === "overview") {
          const reportOverview = (await actions.getReportOverview(selectedDate)) ?? {};
          const mergedOverview = currentDayOverview
            ? {
                ...reportOverview,
                ...currentDayOverview,
                signals_accepted: Number(reportOverview.signals_accepted ?? 0),
                signals_rejected: Number(reportOverview.signals_rejected ?? 0),
                signals_total: Number(reportOverview.signals_total ?? 0),
              }
            : null;
          setOverview(mergedOverview);
          setData([]);
          return;
        }
        if (tab === "positions") {
          setData(currentDayPositions);
          setOverview(null);
          return;
        }
      }

      if (tab === "overview") {
        const result = await actions.getReportOverview(selectedDate);
        setOverview(result);
        setData([]);
      } else {
        let result: Record<string, unknown>[] = [];
        if (tab === "positions") result = await actions.getReportPositions(selectedDate);
        else if (tab === "trades") result = await actions.getReportTrades(selectedDate);
        else result = await actions.getReportSignals(selectedDate);
        setData(result);
        setOverview(null);
        }
    } catch {
      setData([]);
      setOverview(null);
    } finally {
      setLoading(false);
    }
  }, [actions, currentDayOverview, currentDayPositions, isTodaySelected, selectedDate, tab]);

  useEffect(() => {
    if (selectedDate) void loadData();
  }, [selectedDate, tab, loadData]);

  const downloadUrl = selectedDate ? actions.getReportDownloadUrl(selectedDate) : "";
  const showTodayClosedNotice = isTodaySelected && currentDayClosedCount === 0 && tab !== "signals";

  /* -- Compute summary stats for positions tab ----------------- */
  const summary = (() => {
    if (tab !== "positions" || data.length === 0) return null;
    let totalPnl = 0;
    let wins = 0;
    let losses = 0;
    for (const row of data) {
      const pnl = typeof row.pnl === "number" ? row.pnl : 0;
      totalPnl += pnl;
      if (pnl >= 0) wins++;
      else losses++;
    }
    const total = wins + losses;
    const winRate = total > 0 ? ((wins / total) * 100).toFixed(1) : "0";
    return { totalPnl, wins, losses, total, winRate };
  })();

  /* -- Render columns based on tab ----------------------------- */
  function getColumns(): { key: string; label: string }[] {
    if (tab === "positions") return POSITION_COLUMNS;
    if (tab === "trades") return TRADE_COLUMNS;
    if (tab === "signals") return SIGNAL_COLUMNS;
    return [];
  }

  const columns = getColumns();
  const emptyMessage = showTodayClosedNotice
    ? TODAY_REPORT_NOTICE
    : selectedDate
      ? "No data for this date"
      : "Select a date to view reports";

  function renderCellValue(col: { key: string }, row: Record<string, unknown>): ReactNode {
    const val = row[col.key];
    const isPnl = col.key.includes("pnl") || col.key.includes("profit") || col.key.includes("loss");
    const isNum = typeof val === "number";

    if (col.key === "entry_time" || col.key === "exit_time") {
      return <span className="text-mono text-xs">{formatReportTime(val)}</span>;
    }

    if (col.key === "status") {
      const s = String(val ?? "-");
      const isPass = s.toUpperCase() === "PASSED" || s.toUpperCase() === "ACCEPTED";
      return <span className={`badge ${isPass ? "green" : "red"}`}>{s}</span>;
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
            <input
              type="date"
              value={selectedDate}
              onChange={(e) => setSelectedDate(e.target.value)}
              style={{ width: 180 }}
            />
          )}
        </div>
        {downloadUrl && (
          <a
            href={downloadUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="btn primary"
            style={{ textDecoration: "none", padding: "8px 20px", fontSize: 13, fontWeight: 600 }}
          >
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

      {/* Data Table (positions, trades, signals) */}
      {!loading && tab !== "overview" && (
        <section className="panel">
          <div className="panel-head">
            <h3>{REPORT_TABS.find((t) => t.id === tab)?.label}</h3>
            <span className="text-muted text-xs">{data.length} records</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 600 }}>
            <table>
              <thead>
                <tr>
                  {columns.map((col) => (
                    <th key={col.key} style={{ textTransform: "capitalize" }}>{col.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.length === 0 ? (
                  <tr>
                    <td colSpan={columns.length || 1} style={{ textAlign: "center", padding: 32 }}>
                      <span className="text-muted">{emptyMessage}</span>
                    </td>
                  </tr>
                ) : (
                  data.map((row, i) => (
                    <tr key={i}>
                      {columns.map((col) => (
                        <td key={col.key}>{renderCellValue(col, row)}</td>
                      ))}
                    </tr>
                  ))
                )}
                {/* Summary row for positions tab */}
                {summary && (
                  <tr style={{ borderTop: "2px solid var(--border)", fontWeight: 700 }}>
                    <td colSpan={Math.max(columns.length - 3, 1)} style={{ textAlign: "right" }}>Totals:</td>
                    <td className={pnlClass(summary.totalPnl)} style={{ fontFamily: "var(--font-mono)" }}>
                      {formatRupee(summary.totalPnl)}
                    </td>
                    <td></td>
                    <td className="text-muted text-xs">
                      W/L: {summary.wins}/{summary.losses} ({summary.winRate}%)
                    </td>
                    <td className="text-muted text-xs">
                      {summary.total} trades
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
