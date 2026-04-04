import type { NavPage } from "../types";

interface NavItem {
  id: NavPage;
  label: string;
  icon: string;
}

interface SidebarProps {
  current: NavPage;
  connected: boolean;
  items: NavItem[];
  onSelect: (page: NavPage) => void;
  onLogout: () => void;
}

export function Sidebar({ current, connected, items, onSelect, onLogout }: SidebarProps) {
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-mark">RM</div>
        <div className="brand-text">
          <h1>Rank Momentum</h1>
          <p>HFT Momentum v3</p>
        </div>
      </div>

      <nav className="nav-list">
        {items.map((item) => (
          <button
            type="button"
            key={item.id}
            className={`nav-item ${item.id === current ? "active" : ""}`}
            onClick={() => onSelect(item.id)}
          >
            <span className="nav-icon">{item.icon}</span>
            <span>{item.label}</span>
          </button>
        ))}
      </nav>

      <div className="sidebar-footer">
        <div className="sidebar-status">
          <span className={`dot ${connected ? "ok" : "down"}`} />
          <span>{connected ? "Backend connected" : "Backend offline"}</span>
        </div>
        <button type="button" className="sidebar-logout-btn" onClick={onLogout}>
          <span style={{ fontSize: 14, opacity: 0.7 }}>{"\u2190"}</span>
          <span>Logout</span>
        </button>
      </div>
    </aside>
  );
}
