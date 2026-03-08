import { useCallback, useEffect, useRef, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";
import { FormSection, PasswordField } from "../components/FormField";

/* ──────────────────────────────────────────────────────────────
   Credentials Page — Upstox + Google Sheets credential editor.
   Edits are LOCAL-only until Save is pressed.
   Uses useRuntimeActions() so polls never cause re-renders.
   ────────────────────────────────────────────────────────────── */

type Tab = "upstox" | "google_sheets";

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

  const [tab, setTab] = useState<Tab>("upstox");
  const [configData, setConfigData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ message: string; ok: boolean } | null>(null);
  const [testResult, setTestResult] = useState<{ ok: boolean; label: string } | null>(null);
  const [testing, setTesting] = useState(false);

  const loadedRef = useRef(false);

  /* ── Load credentials from backend ─────────────────────────── */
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

  /* ── Local-only patch (no network call) ────────────────────── */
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

  /* ── Save full config to backend ───────────────────────────── */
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

  /* ── Test connectivity for current tab's service ─────────────── */
  async function handleTest() {
    setTesting(true);
    setTestResult(null);
    const result = await actions.runConnectivityTest();
    if (result) {
      if (tab === "upstox") {
        setTestResult({
          ok: result.upstox ?? false,
          label: result.upstox ? "Upstox connected" : "Upstox unreachable",
        });
      } else {
        setTestResult({
          ok: result.google_sheets ?? false,
          label: result.google_sheets ? "Google Sheets connected" : "Google Sheets unreachable",
        });
      }
    } else {
      setTestResult({ ok: false, label: "Connectivity test failed" });
    }
    setTesting(false);
  }

  /* ── Render ─────────────────────────────────────────────────── */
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

      {/* ── Save / Test Bar ────────────────────────────────────────── */}
      <div className="save-bar">
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <button
            type="button"
            className="btn ghost sm"
            disabled={testing}
            onClick={() => void handleTest()}
          >
            {testing ? "Testing..." : `Test ${tab === "upstox" ? "Upstox" : "Google Sheets"}`}
          </button>
          {testResult ? (
            <span className={testResult.ok ? "text-success text-sm" : "text-danger text-sm"}>
              {testResult.ok ? "\u2713" : "\u2717"} {testResult.label}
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

      {/* ── Tab Bar ──────────────────────────────────────────────── */}
      <div className="tab-bar">
        <button
          type="button"
          className={`tab-btn ${tab === "upstox" ? "active" : ""}`}
          onClick={() => { setTab("upstox"); setTestResult(null); }}
        >
          Upstox
        </button>
        <button
          type="button"
          className={`tab-btn ${tab === "google_sheets" ? "active" : ""}`}
          onClick={() => { setTab("google_sheets"); setTestResult(null); }}
        >
          Google Sheets
        </button>
      </div>

      {/* ── Upstox Tab ───────────────────────────────────────────── */}
      {tab === "upstox" ? (
        <FormSection title="UPSTOX API">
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
      ) : null}

      {/* ── Google Sheets Tab ────────────────────────────────────── */}
      {tab === "google_sheets" ? (
        <>
          <FormSection title="GOOGLE SHEETS">
            <PasswordField
              label="Spreadsheet Name"
              desc="Name of the target spreadsheet"
              keyPath="google_sheets.spreadsheet_name"
              config={configData}
              onPatch={localPatch}
              width="lg"
            />
            <PasswordField
              label="Spreadsheet ID"
              desc="Google Sheets spreadsheet ID from the URL"
              keyPath="google_sheets.spreadsheet_id"
              config={configData}
              onPatch={localPatch}
              width="lg"
            />
          </FormSection>

          <FormSection title="SERVICE ACCOUNT">
            <PasswordField
              label="Client Email"
              desc="Service account email address"
              keyPath="google_sheets.client_email"
              config={configData}
              onPatch={localPatch}
              width="lg"
            />
            <PasswordField
              label="Project ID"
              desc="Google Cloud project ID"
              keyPath="google_sheets.project_id"
              config={configData}
              onPatch={localPatch}
              width="lg"
            />
            <PasswordField
              label="Private Key ID"
              desc="Service account private key identifier"
              keyPath="google_sheets.private_key_id"
              config={configData}
              onPatch={localPatch}
              width="lg"
            />
          </FormSection>
        </>
      ) : null}

      {/* ── Test Connection ────────────────────────────────────────── */}
      <div className="card" style={{ display: "flex", alignItems: "center", gap: 12, padding: "12px 16px" }}>
        <button
          type="button"
          className="btn primary sm"
          disabled={testing}
          onClick={() => void handleTest()}
        >
          {testing ? "Testing..." : `Test ${tab === "upstox" ? "Upstox" : "Google Sheets"}`}
        </button>
        {testResult ? (
          <span className={testResult.ok ? "text-success text-sm" : "text-danger text-sm"}>
            {testResult.ok ? "\u2713" : "\u2717"} {testResult.label}
          </span>
        ) : null}
      </div>
    </div>
  );
}
