import { useState } from "react";

interface LoginPageProps {
  defaultHost: string;
  defaultUser: string;
  defaultPassword: string;
  busy: boolean;
  error: string | null;
  onLogin: (host: string, username: string, password: string) => Promise<void>;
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

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    await onLogin(host, username, password);
  }

  return (
    <main className="login-shell">
      <section className="login-card">
        <h1>Rank Momentum Desktop</h1>
        <p>Connect to backend control plane</p>
        <form onSubmit={submit} className="form">
          <label>
            Backend URL
            <input value={host} onChange={(e) => setHost(e.target.value)} placeholder="http://127.0.0.1:8080" />
          </label>
          <label>
            Username
            <input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="admin" />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="trading123"
            />
          </label>
          {error ? <div className="danger-text">{error}</div> : null}
          <button type="submit" className="btn primary wide" disabled={busy}>
            {busy ? "Authenticating..." : "Login"}
          </button>
        </form>
      </section>
    </main>
  );
}

