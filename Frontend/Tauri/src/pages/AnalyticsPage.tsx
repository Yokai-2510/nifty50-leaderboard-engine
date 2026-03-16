import { useCallback, useEffect, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";

type AnalyticsTab = "live_lb" | "pre_market" | "post_settlement" | "market_open" | "eod" | "overtakes";

const TABS: { id: AnalyticsTab; label: string }[] = [
  { id: "live_lb", label: "Live Leaderboard" },
  { id: "pre_market", label: "Pre Market" },
  { id: "post_settlement", label: "Post Settlement" },
  { id: "market_open", label: "Market Open" },
  { id: "eod", label: "EOD" },
  { id: "overtakes", label: "Overtake Logs" },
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

export function AnalyticsPage() {
  const actions = useRuntimeActions();
  const [tab, setTab] = useState<AnalyticsTab>("live_lb");
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [overtakes, setOvertakes] = useState<Record<string, unknown>[]>([]);
  const [loading, setLoading] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  const loadLiveLeaderboard = useCallback(async () => {
    setLoading(true);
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

  useEffect(() => {
    setData(null);
    setOvertakes([]);
    setLastUpdated(null);
    if (tab === "live_lb") void loadLiveLeaderboard();
    else if (tab === "overtakes") void loadOvertakes();
    else void loadSnapshot(SNAPSHOT_MAP[tab] ?? tab);
  }, [tab, loadLiveLeaderboard, loadSnapshot, loadOvertakes]);

  // Auto-refresh live leaderboard every 2s
  useEffect(() => {
    if (tab !== "live_lb") return;
    const interval = setInterval(() => void loadLiveLeaderboard(), 2000);
    return () => clearInterval(interval);
  }, [tab, loadLiveLeaderboard]);

  const leaderboard = data as Record<string, unknown> | null;
  const gainers = (leaderboard?.leaderboard as Record<string, unknown>)?.top_gainers as Record<string, unknown>[] ??
                  (leaderboard?.top_gainers as Record<string, unknown>[]) ?? [];
  const losers = (leaderboard?.leaderboard as Record<string, unknown>)?.top_losers as Record<string, unknown>[] ??
                 (leaderboard?.top_losers as Record<string, unknown>[]) ?? [];

  const isSnapshotTab = tab !== "live_lb" && tab !== "overtakes";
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

      {/* Timestamp bar */}
      {lastUpdated && !loading && tab !== "overtakes" && (
        <div style={{ display: "flex", justifyContent: "flex-end", padding: "0 4px" }}>
          <span className="text-muted text-xs">Last updated: {lastUpdated}</span>
        </div>
      )}

      {/* Snapshot not captured message */}
      {snapshotEmpty && (
        <section className="panel" style={{ padding: 40, textAlign: "center" }}>
          <span className="text-muted">Snapshot not yet captured</span>
        </section>
      )}

      {/* Leaderboard views (Live, Pre Market, Post Settlement, Market Open, EOD) */}
      {tab !== "overtakes" && !loading && !snapshotEmpty && (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
          {/* Gainers */}
          <section className="panel">
            <div className="panel-head">
              <h3 className="text-success">Top Gainers</h3>
              <span className="text-muted text-xs">{gainers.length} stocks</span>
            </div>
            <div className="table-wrap" style={{ maxHeight: 500 }}>
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Symbol</th>
                    <th>LTP</th>
                    <th>Change %</th>
                  </tr>
                </thead>
                <tbody>
                  {gainers.length === 0 ? (
                    <tr><td colSpan={4} style={{ textAlign: "center", padding: 24 }}><span className="text-muted">No data available</span></td></tr>
                  ) : (
                    gainers.slice(0, 50).map((item, i) => (
                      <tr key={String(item.symbol ?? i)}>
                        <td className="text-muted">{(item.rank as number) ?? i + 1}</td>
                        <td style={{ fontWeight: 600 }}>{String(item.symbol ?? "-")}</td>
                        <td>{formatNum(item.ltp as number)}</td>
                        <td className={pctClass(item.change_pct as number)}>
                          {formatPct(item.change_pct as number)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {/* Losers */}
          <section className="panel">
            <div className="panel-head">
              <h3 className="text-danger">Top Losers</h3>
              <span className="text-muted text-xs">{losers.length} stocks</span>
            </div>
            <div className="table-wrap" style={{ maxHeight: 500 }}>
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Symbol</th>
                    <th>LTP</th>
                    <th>Change %</th>
                  </tr>
                </thead>
                <tbody>
                  {losers.length === 0 ? (
                    <tr><td colSpan={4} style={{ textAlign: "center", padding: 24 }}><span className="text-muted">No data available</span></td></tr>
                  ) : (
                    losers.slice(0, 50).map((item, i) => (
                      <tr key={String(item.symbol ?? i)}>
                        <td className="text-muted">{(item.rank as number) ?? i + 1}</td>
                        <td style={{ fontWeight: 600 }}>{String(item.symbol ?? "-")}</td>
                        <td>{formatNum(item.ltp as number)}</td>
                        <td className={pctClass(item.change_pct as number)}>
                          {formatPct(item.change_pct as number)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {/* Overtake Logs */}
      {tab === "overtakes" && !loading && (
        <section className="panel">
          <div className="panel-head">
            <h3>Overtake Events</h3>
            <span className="text-muted text-xs">{overtakes.length} events</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 600 }}>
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
                      <td className="text-mono text-xs">{String(evt.timestamp_ist ?? evt.timestamp ?? "-")}</td>
                      <td style={{ fontWeight: 600 }}>{String(evt.symbol ?? "-")}</td>
                      <td>
                        <span className={`badge ${String(evt.category) === "GAINER" ? "green" : "red"}`}>
                          {String(evt.category ?? "-")}
                        </span>
                      </td>
                      <td>{String(evt.prev_rank ?? "-")}</td>
                      <td>{String(evt.new_rank ?? "-")}</td>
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
    </div>
  );
}
