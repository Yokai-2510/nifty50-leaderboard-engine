import type { NavPage } from "../types";

interface NavItem {
  id: NavPage;
  label: string;
  caption: string;
}

interface SidebarProps {
  current: NavPage;
  connected: boolean;
  items: NavItem[];
  onSelect: (page: NavPage) => void;
}

export function Sidebar({ current, connected, items, onSelect }: SidebarProps) {
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-mark">RM</div>
        <div>
          <h1>Rank Momentum</h1>
          <p>Desktop Control Panel</p>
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
            <span>{item.label}</span>
            <small>{item.caption}</small>
          </button>
        ))}
      </nav>

      <div className="sidebar-footer">
        <span className={`dot ${connected ? "ok" : "down"}`} />
        <span>{connected ? "Backend connected" : "Backend disconnected"}</span>
      </div>
    </aside>
  );
}

