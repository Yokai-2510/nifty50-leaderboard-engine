import { useEffect, useMemo, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";

/* Analytics — historical performance insights across all sessions:
   overall totals, a per-strategy breakdown, and a per-date P&L series. */

function fmtRupee(v: unknown): string {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n);
}

function num(v: unknown, d = 0): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : d;
}

function pnlClass(v: unknown): string {
  const n = Number(v);
  return n > 0 ? "text-success" : n < 0 ? "text-danger" : "";
}

const STRATEGY_LABELS: Record<string, string> = {
  bootstrap: "Bootstrap Orders",
  leaderboard_overtake: "TG/TL Leaderboard Overtake",
  volume_overtake: "Volume Ratio Overtake",   // retired — kept for historical trades
  nd_threshold: "Net Delta Threshold",
  triad: "TRIAD Flow-Structure",
  odc: "Opening Drive Capture",
  unknown: "Unattributed",
};

function stratLabel(id: unknown): string {
  const s = String(id ?? "");
  return STRATEGY_LABELS[s] ?? s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function InsightsPage() {
  const actions = useRuntimeActions();
  const [data, setData] = useState<{ overall: Record<string, unknown>; by_strategy: Record<string, unknown>[]; by_date: Record<string, unknown>[] } | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      const res = await actions.getInsights();
      if (!cancelled) { setData(res); setLoading(false); }
    };
    void load();
    const timer = window.setInterval(() => void load(), 15000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [actions]);

  const overall = data?.overall ?? {};
  const byStrategy = data?.by_strategy ?? [];
  const byDate = data?.by_date ?? [];

  // Simple equity curve (cumulative P&L over sessions) for the sparkline.
  const curve = useMemo(() => {
    let cum = 0;
    return byDate.map((d) => { cum += num(d.pnl); return cum; });
  }, [byDate]);

  const curvePath = useMemo(() => {
    if (curve.length < 2) return "";
    const min = Math.min(0, ...curve);
    const max = Math.max(0, ...curve);
    const range = max - min || 1;
    const w = 100, h = 32;
    return curve.map((v, i) => {
      const x = (i / (curve.length - 1)) * w;
      const y = h - ((v - min) / range) * h;
      return `${i === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`;
    }).join(" ");
  }, [curve]);

  if (loading) return <div className="page-stack"><p className="text-muted">Loading analytics…</p></div>;

  const totalPnl = num(overall.pnl);
  const best = overall.best_day as Record<string, unknown> | null | undefined;
  const worst = overall.worst_day as Record<string, unknown> | null | undefined;

  return (
    <div className="page-stack">
      {/* Overall headline cards */}
      <section style={{ display: "grid", gridTemplateColumns: "repeat(4,1fr)", gap: 12 }}>
        <div className="info-card">
          <div className="info-card-header">Total Net P&amp;L</div>
          <div className={`info-value ${pnlClass(totalPnl)}`} style={{ fontSize: 22, fontWeight: 800, padding: "6px 0" }}>{fmtRupee(totalPnl)}</div>
          <div className="text-muted text-xs">across {num(overall.sessions)} session(s)</div>
        </div>
        <div className="info-card">
          <div className="info-card-header">Total Trades</div>
          <div className="info-value" style={{ fontSize: 22, fontWeight: 800, padding: "6px 0" }}>{num(overall.trades)}</div>
          <div className="text-muted text-xs">{num(overall.wins)}W / {num(overall.losses)}L</div>
        </div>
        <div className="info-card">
          <div className="info-card-header">Win Rate</div>
          <div className={`info-value ${num(overall.win_rate) >= 50 ? "text-success" : "text-warning"}`} style={{ fontSize: 22, fontWeight: 800, padding: "6px 0" }}>{num(overall.win_rate).toFixed(1)}%</div>
          <div className="text-muted text-xs">profit factor {num(overall.profit_factor).toFixed(2)}</div>
        </div>
        <div className="info-card">
          <div className="info-card-header">Avg / Trade</div>
          <div className={`info-value ${pnlClass(overall.avg_pnl)}`} style={{ fontSize: 22, fontWeight: 800, padding: "6px 0" }}>{fmtRupee(overall.avg_pnl)}</div>
          <div className="text-muted text-xs">charges {fmtRupee(overall.charges)}</div>
        </div>
      </section>

      {/* Equity curve */}
      {curve.length >= 2 && (
        <section className="panel">
          <div className="panel-head"><h3>Cumulative P&amp;L</h3>
            <span className="text-muted text-xs">
              best {best ? `${best.date} (${fmtRupee(best.pnl)})` : "—"} · worst {worst ? `${worst.date} (${fmtRupee(worst.pnl)})` : "—"}
            </span>
          </div>
          <svg viewBox="0 0 100 32" preserveAspectRatio="none" style={{ width: "100%", height: 90 }}>
            <path d={curvePath} fill="none" stroke={totalPnl >= 0 ? "var(--success)" : "var(--danger)"} strokeWidth="0.7" vectorEffect="non-scaling-stroke" />
          </svg>
        </section>
      )}

      {/* Per-strategy breakdown */}
      <section className="panel">
        <div className="panel-head"><h3>By Strategy</h3><span className="text-muted text-xs">{byStrategy.length} strategies traded</span></div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Strategy</th><th>Trades</th><th>Win Rate</th><th>Net P&amp;L</th><th>Avg / Trade</th><th>Profit Factor</th><th>Gross Profit</th><th>Gross Loss</th>
              </tr>
            </thead>
            <tbody>
              {byStrategy.length === 0 ? (
                <tr><td colSpan={8} style={{ textAlign: "center", padding: 28 }}><span className="text-muted">No trades recorded yet</span></td></tr>
              ) : byStrategy.map((s, i) => (
                <tr key={i}>
                  <td><span className="badge blue" style={{ fontSize: 10 }}>{stratLabel(s.strategy)}</span></td>
                  <td className="mono">{num(s.trades)}</td>
                  <td className={`mono ${num(s.win_rate) >= 50 ? "text-success" : "text-warning"}`}>{num(s.win_rate).toFixed(1)}%</td>
                  <td className={`mono ${pnlClass(s.pnl)}`} style={{ fontWeight: 700 }}>{fmtRupee(s.pnl)}</td>
                  <td className={`mono ${pnlClass(s.avg_pnl)}`}>{fmtRupee(s.avg_pnl)}</td>
                  <td className="mono">{num(s.profit_factor).toFixed(2)}</td>
                  <td className="mono text-success">{fmtRupee(s.gross_profit)}</td>
                  <td className="mono text-danger">{fmtRupee(s.gross_loss)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Per-date series */}
      <section className="panel">
        <div className="panel-head"><h3>By Session</h3><span className="text-muted text-xs">{byDate.length} sessions</span></div>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Date</th><th>Trades</th><th>Net P&amp;L</th></tr></thead>
            <tbody>
              {byDate.length === 0 ? (
                <tr><td colSpan={3} style={{ textAlign: "center", padding: 28 }}><span className="text-muted">No sessions yet</span></td></tr>
              ) : [...byDate].reverse().map((d, i) => (
                <tr key={i}>
                  <td className="mono">{String(d.date)}</td>
                  <td className="mono">{num(d.trades)}</td>
                  <td className={`mono ${pnlClass(d.pnl)}`} style={{ fontWeight: 700 }}>{fmtRupee(d.pnl)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
