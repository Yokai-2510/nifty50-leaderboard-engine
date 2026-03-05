import { StatCard } from "../components/StatCard";
import type { BackendStatus } from "../types";

interface StatusPageProps {
  status: BackendStatus | null;
  connected: boolean;
  lastStatusAt: string | null;
  lastPositionsAt: string | null;
}

export function StatusPage({ status, connected, lastStatusAt, lastPositionsAt }: StatusPageProps) {
  const hb = status?.heartbeats ?? {};
  const heartbeatRows = Object.entries(hb).sort((a, b) => a[0].localeCompare(b[0]));

  return (
    <div className="page-stack">
      <section className="card-grid">
        <StatCard title="Connected" value={connected ? "Yes" : "No"} tone={connected ? "good" : "danger"} />
        <StatCard title="Session Date" value={status?.session_date ?? "-"} />
        <StatCard title="Instance ID" value={status?.instance_id ?? "-"} />
        <StatCard title="Market Status" value={status?.market_status ?? "-"} />
        <StatCard title="Last Status Poll" value={formatTime(lastStatusAt)} />
        <StatCard title="Last Positions Poll" value={formatTime(lastPositionsAt)} />
      </section>

      <section className="panel">
        <div className="panel-head">
          <h3>Service Heartbeats</h3>
          <span>{heartbeatRows.length} services</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Service</th>
                <th>Last Tick (epoch)</th>
              </tr>
            </thead>
            <tbody>
              {heartbeatRows.map(([key, value]) => (
                <tr key={key}>
                  <td>{key}</td>
                  <td>{String(value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function formatTime(value: string | null): string {
  if (!value) {
    return "-";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString("en-IN", {
    hour12: false,
  });
}

