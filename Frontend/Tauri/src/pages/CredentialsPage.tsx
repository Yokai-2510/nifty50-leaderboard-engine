import { useCallback, useEffect, useRef, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";
import { FormSection, PasswordField } from "../components/FormField";

/* ──────────────────────────────────────────────────────────────
   Credentials Page — account profiles + Upstox credential editor.
   Multiple named credential sets live under `profiles`; the active
   profile's values are applied over the flat `upstox` block by the
   backend loader. Edits are LOCAL-only until Save is pressed.
   ────────────────────────────────────────────────────────────── */

const PROFILE_KEYS = ["api_key", "api_secret", "redirect_uri", "totp_key", "mobile_no", "pin"] as const;

function setNested(obj: Record<string, unknown>, path: string, value: unknown): Record<string, unknown> {
  const clone = structuredClone(obj);
  const keys = path.split(".");
  let cursor: Record<string, unknown> = clone;
  for (let i = 0; i < keys.length - 1; i++) {
    if (!cursor[keys[i]] || typeof cursor[keys[i]] !== "object") {
      cursor[keys[i]] = {};
    }
    cursor = cursor[keys[i]] as Record<string, unknown>;
  }
  cursor[keys[keys.length - 1]] = value;
  return clone;
}

export function CredentialsPage() {
  const actions = useRuntimeActions();

  const [configData, setConfigData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [testResult, setTestResult] = useState<{ ok: boolean; label: string } | null>(null);
  const [testing, setTesting] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [connectResult, setConnectResult] = useState<{ ok: boolean; label: string } | null>(null);
  const [newProfileName, setNewProfileName] = useState("");

  const loadedRef = useRef(false);

  /* -- Load credentials from backend ---------------------------- */
  const loadCredentials = useCallback(async () => {
    setLoading(true);
    const data = await actions.loadConfigFile("credentials");
    if (data) {
      setConfigData(data);
      setDirty(false);
    }
    setLoading(false);
  }, [actions]);

  useEffect(() => {
    if (!loadedRef.current) {
      loadedRef.current = true;
      void loadCredentials();
    }
  }, [loadCredentials]);

  /* -- Local-only patch (no network call) ----------------------- */
  const localPatch = useCallback(
    async (_keyPath: string, value: unknown): Promise<{ ok?: boolean }> => {
      setConfigData((prev) => {
        if (!prev) return prev;
        return setNested(prev, _keyPath, value);
      });
      setDirty(true);
      return { ok: true };
    },
    [],
  );

  /* -- Save full config to backend ------------------------------ */
  async function handleSave() {
    if (!configData) return;
    setSaving(true);
    setToast(null);
    const result = await actions.saveConfigFile("credentials", configData);
    const ok = result.ok ?? false;
    setToast({
      message: result.message || (ok ? "Credentials saved" : "Save failed"),
      ok,
    });
    if (ok) setDirty(false);
    setSaving(false);
    setTimeout(() => setToast(null), 4000);
  }

  /* -- Test Upstox connectivity --------------------------------- */
  async function handleTest() {
    setTesting(true);
    setTestResult(null);
    const result = await actions.runConnectivityTest();
    if (result) {
      setTestResult({
        ok: result.upstox ?? false,
        label: result.upstox ? "Upstox connected" : "Upstox unreachable",
      });
    } else {
      setTestResult({ ok: false, label: "Connectivity test failed" });
    }
    setTesting(false);
  }

  /* -- Connect Upstox (full auth validation) -------------------- */
  async function handleConnect() {
    // Save first if there are unsaved changes
    if (dirty && configData) {
      setSaving(true);
      const saveRes = await actions.saveConfigFile("credentials", configData);
      setSaving(false);
      if (!saveRes.ok) {
        setConnectResult({ ok: false, label: "Save failed — fix credentials and retry" });
        return;
      }
      setDirty(false);
    }
    setConnecting(true);
    setConnectResult(null);
    const result = await actions.validateCreds();
    setConnectResult({
      ok: result.ok ?? false,
      label: result.message || (result.ok ? "Upstox connected" : "Connection failed"),
    });
    setConnecting(false);
  }

  /* -- Profiles ------------------------------------------------- */
  const profiles = (configData?.profiles ?? {}) as Record<string, Record<string, unknown>>;
  const activeProfile = String(configData?.active_profile ?? "");

  function saveCurrentAsProfile(name: string) {
    setConfigData((prev) => {
      if (!prev) return prev;
      const upstox = (prev.upstox ?? {}) as Record<string, unknown>;
      const snapshot: Record<string, unknown> = {};
      PROFILE_KEYS.forEach((k) => { snapshot[k] = upstox[k] ?? ""; });
      const nextProfiles = { ...((prev.profiles ?? {}) as Record<string, unknown>), [name]: snapshot };
      return { ...prev, profiles: nextProfiles, active_profile: name };
    });
    setNewProfileName("");
    setDirty(true);
  }

  function activateProfile(name: string) {
    setConfigData((prev) => {
      if (!prev) return prev;
      const prof = ((prev.profiles ?? {}) as Record<string, Record<string, unknown>>)[name];
      if (!prof) return prev;
      const upstox = { ...((prev.upstox ?? {}) as Record<string, unknown>) };
      PROFILE_KEYS.forEach((k) => {
        const v = prof[k];
        if (v !== undefined && v !== "") upstox[k] = v;
      });
      return { ...prev, upstox, active_profile: name };
    });
    setDirty(true);
  }

  function deleteProfile(name: string) {
    setConfigData((prev) => {
      if (!prev) return prev;
      const nextProfiles = { ...((prev.profiles ?? {}) as Record<string, unknown>) };
      delete nextProfiles[name];
      const next: Record<string, unknown> = { ...prev, profiles: nextProfiles };
      if (String(prev.active_profile ?? "") === name) next.active_profile = "";
      return next;
    });
    setDirty(true);
  }

  /* -- Render --------------------------------------------------- */
  if (loading || !configData) {
    return (
      <div className="page-stack">
        <div className="card" style={{ textAlign: "center", padding: "40px 16px" }}>
          <p className="text-muted">Loading credentials...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="page-stack">
      {toast ? (
        <div className={`toast ${toast.ok ? "success" : "danger"}`}>{toast.message}</div>
      ) : null}

      {/* -- Save / Test / Connect Bar ------------------------------ */}
      <div className="save-bar">
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn primary"
            disabled={testing}
            onClick={() => void handleTest()}
            style={{ padding: "7px 18px", fontSize: 13, fontWeight: 600 }}
          >
            {testing ? "Testing..." : "Test Upstox"}
          </button>
          {testResult ? (
            <span className={testResult.ok ? "text-success text-sm" : "text-danger text-sm"}>
              {testResult.ok ? "\u2713" : "\u2717"} {testResult.label}
            </span>
          ) : null}
          <button
            type="button"
            className="btn sm"
            disabled={connecting || saving}
            onClick={() => void handleConnect()}
            style={{
              padding: "7px 18px",
              fontSize: 13,
              fontWeight: 700,
              backgroundColor: "var(--success)",
              color: "#fff",
              border: "1px solid var(--success)",
            }}
          >
            {connecting ? "Connecting..." : "Connect Upstox"}
          </button>
          {connectResult ? (
            <span className={connectResult.ok ? "text-success text-sm" : "text-danger text-sm"}>
              {connectResult.ok ? "\u2713" : "\u2717"} {connectResult.label}
            </span>
          ) : null}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span className={`save-status ${dirty ? "dirty" : ""}`}>
            {dirty ? "Unsaved changes" : "No changes"}
          </span>
          <button
            type="button"
            className="btn primary sm"
            disabled={saving || !dirty}
            onClick={() => void handleSave()}
          >
            {saving ? "Saving..." : "Save"}
          </button>
        </div>
      </div>

      {/* -- Account Profiles --------------------------------------- */}
      <FormSection title="ACCOUNT PROFILES">
        <div style={{ gridColumn: "1 / -1" }}>
          <p className="text-muted" style={{ fontSize: 12, marginBottom: 12 }}>
            Named credential sets. <strong>Activate</strong> copies a profile into the active
            credentials below; <strong>Save as profile</strong> stores the current form under a
            name. Changes apply after Save (the backend re-reads on restart / Connect Upstox).
          </p>
          {Object.keys(profiles).length === 0 && (
            <p className="text-muted" style={{ fontSize: 12, marginBottom: 12 }}>No profiles yet.</p>
          )}
          {Object.entries(profiles).map(([name, prof]) => (
            <div key={name} className="card" style={{ display: "flex", alignItems: "center", gap: 12, padding: "10px 14px", marginBottom: 8 }}>
              <span style={{ fontWeight: 700 }}>{name}</span>
              {activeProfile === name && <span className="badge green" style={{ fontSize: 10 }}>ACTIVE</span>}
              <span className="text-muted text-mono" style={{ fontSize: 11, marginRight: "auto" }}>
                key …{String((prof as Record<string, unknown>).api_key ?? "").slice(-4)} · mob …{String((prof as Record<string, unknown>).mobile_no ?? "").slice(-4)}
              </span>
              <button type="button" className="btn ghost sm" disabled={activeProfile === name} onClick={() => activateProfile(name)}>
                Activate
              </button>
              <button type="button" className="btn danger sm" onClick={() => deleteProfile(name)}>
                Delete
              </button>
            </div>
          ))}
          <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 10 }}>
            <input
              type="text"
              value={newProfileName}
              placeholder="Profile name (e.g. main-account)"
              onChange={(e) => setNewProfileName(e.target.value)}
              style={{ minWidth: 240 }}
            />
            <button
              type="button"
              className="btn primary sm"
              disabled={!newProfileName.trim()}
              onClick={() => saveCurrentAsProfile(newProfileName.trim())}
            >
              Save current as profile
            </button>
          </div>
        </div>
      </FormSection>

      {/* -- Upstox API Credentials (active set) -------------------- */}
      <FormSection title={`UPSTOX API${activeProfile ? ` — ACTIVE PROFILE: ${activeProfile}` : ""}`}>
        <PasswordField
          label="API Key"
          desc="Your Upstox API key"
          keyPath="upstox.api_key"
          config={configData}
          onPatch={localPatch}
          width="lg"
        />
        <PasswordField
          label="API Secret"
          desc="Your Upstox API secret"
          keyPath="upstox.api_secret"
          config={configData}
          onPatch={localPatch}
          width="lg"
        />
        <PasswordField
          label="Redirect URI"
          desc="OAuth redirect URI registered with Upstox"
          keyPath="upstox.redirect_uri"
          config={configData}
          onPatch={localPatch}
          width="lg"
        />
        <PasswordField
          label="TOTP Key"
          desc="TOTP seed for automated login"
          keyPath="upstox.totp_key"
          config={configData}
          onPatch={localPatch}
          width="lg"
        />
        <PasswordField
          label="Mobile Number"
          desc="Registered mobile number"
          keyPath="upstox.mobile_no"
          config={configData}
          onPatch={localPatch}
          width="lg"
        />
        <PasswordField
          label="PIN"
          desc="Upstox login PIN"
          keyPath="upstox.pin"
          config={configData}
          onPatch={localPatch}
          width="lg"
        />
      </FormSection>

    </div>
  );
}
