import { useState } from "react";

interface LoginPageProps {
  defaultHost: string;
  defaultUser: string;
  defaultPassword: string;
  busy: boolean;
  error: string | null;
  onLogin: (host: string, username: string, password: string) => void;
}

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

export function LoginPage({
  defaultHost,
  defaultUser,
  defaultPassword,
  busy,
  error,
  onLogin,
}: LoginPageProps) {
  const [host, setHost] = useState(defaultHost);
  const [username, setUsername] = useState(defaultUser);
  const [password, setPassword] = useState(defaultPassword);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    onLogin(host, username, password);
  }

  return (
    <main className="login-shell">
      <section className="login-container">
        {/* ── Left: Greeting ────────────────────────────────────── */}
        <div className="login-greeting">
          <div className="brand-mark">OT</div>
          <h1>Obsidian Trading Terminal</h1>
          <p className="login-subtitle">
            Nifty 50 Constituents Algo Trading Setup — bootstrap, leaderboard-overtake, and volume-ratio-overtake strategies.
          </p>
          {username && (
            <div className="login-user-greeting">
              {getGreeting()},
              <strong>{username}</strong>
            </div>
          )}
        </div>

        {/* ── Right: Login Form ─────────────────────────────────── */}
        <div className="login-form-side">
          <h2>Connect to Backend</h2>

          {error && <div className="login-error">{error}</div>}

          <form onSubmit={submit}>
            <div className="form-group">
              <label className="form-label">Backend URL</label>
              <input
                value={host}
                onChange={(e) => setHost(e.target.value)}
                placeholder="http://127.0.0.1:8080"
              />
            </div>
            <div className="form-group">
              <label className="form-label">Username</label>
              <input
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="admin"
              />
            </div>
            <div className="form-group" style={{ marginBottom: 20 }}>
              <label className="form-label">Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
              />
            </div>
            <button type="submit" className="btn primary wide" disabled={busy}>
              {busy ? "Connecting..." : "Connect & Login"}
            </button>
          </form>
        </div>
      </section>
    </main>
  );
}
