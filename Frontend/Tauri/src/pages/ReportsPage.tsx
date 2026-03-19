import { useCallback, useEffect, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";

type ReportTab = "positions" | "trades" | "signals";

const REPORT_TABS: { id: ReportTab; label: string }[] = [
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

function formatRupee(value: number | undefined): string {
  if (value === undefined || value === null || !Number.isFinite(value)) return "-";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(value);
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

export function ReportsPage() {
  const actions = useRuntimeActions();
  const [dates, setDates] = useState<string[]>([]);
  const [selectedDate, setSelectedDate] = useState("");
  const [tab, setTab] = useState<ReportTab>("positions");
  const [data, setData] = useState<Record<string, unknown>[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingDates, setLoadingDates] = useState(true);

  useEffect(() => {
    setLoadingDates(true);
    actions.getReportDates().then((d) => {
      setDates(d);
      if (d.length > 0 && !selectedDate) setSelectedDate(d[0]);
      else if (d.length === 0) setSelectedDate(todayDateStr());
      setLoadingDates(false);
    });
  }, [actions]);

  const loadData = useCallback(async () => {
    if (!selectedDate) return;
    setLoading(true);
    try {
      let result: Record<string, unknown>[] = [];
      if (tab === "positions") result = await actions.getReportPositions(selectedDate);
      else if (tab === "trades") result = await actions.getReportTrades(selectedDate);
      else result = await actions.getReportSignals(selectedDate);
      setData(result);
    } catch {
      setData([]);
    }
    setLoading(false);
  }, [actions, selectedDate, tab]);

  useEffect(() => {
    if (selectedDate) void loadData();
  }, [selectedDate, tab, loadData]);

  const downloadUrl = selectedDate ? actions.getReportDownloadUrl(selectedDate) : "";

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

  function renderCellValue(col: { key: string }, row: Record<string, unknown>): React.ReactNode {
    const val = row[col.key];
    const isPnl = col.key.includes("pnl") || col.key.includes("profit") || col.key.includes("loss");
    const isNum = typeof val === "number";

    if (col.key === "status") {
      const s = String(val ?? "-");
      const isPass = s.toUpperCase() === "PASSED" || s.toUpperCase() === "ACCEPTED";
      return <span className={`badge ${isPass ? "green" : "red"}`}>{s}</span>;
    }

    if (isPnl && isNum) {
      return <span className={pnlClass(val as number)} style={{ fontFamily: "var(--font-mono)" }}>{formatRupee(val as number)}</span>;
    }

    if (col.key === "pnl_pct" && isNum) {
      const v = val as number;
      return <span className={pnlClass(v)} style={{ fontFamily: "var(--font-mono)" }}>{`${v >= 0 ? "+" : ""}${v.toFixed(2)}%`}</span>;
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

      {/* Data Table */}
      {!loading && (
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
                      <span className="text-muted">{selectedDate ? "No data for this date" : "Select a date to view reports"}</span>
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
                    <td colSpan={5} style={{ textAlign: "right" }}>Totals:</td>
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
