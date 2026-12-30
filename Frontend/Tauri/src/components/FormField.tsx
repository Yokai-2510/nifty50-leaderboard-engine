import { useCallback, useRef, type ReactNode } from "react";

/* ──────────────────────────────────────────────────────────────
   Shared form controls for config editing pages.
   SavedFlash removed — pages that use local-patch + Save button
   provide their own feedback via the save-bar.
   ────────────────────────────────────────────────────────────── */

type PatchFn = (keyPath: string, value: unknown) => Promise<{ ok?: boolean }>;

function getNestedValue(obj: Record<string, unknown>, path: string): unknown {
  return path.split(".").reduce<unknown>((acc, key) => {
    if (acc && typeof acc === "object") return (acc as Record<string, unknown>)[key];
    return undefined;
  }, obj);
}

interface BaseProps {
  label: string;
  desc?: string;
  keyPath: string;
  config: Record<string, unknown>;
  onPatch: PatchFn;
}

/* ── Toggle Switch ────────────────────────────────────────────── */
export function SwitchField({ label, desc, keyPath, config, onPatch }: BaseProps) {
  const value = Boolean(getNestedValue(config, keyPath));

  const handleChange = useCallback(async () => {
    await onPatch(keyPath, !value);
  }, [keyPath, value, onPatch]);

  return (
    <div className="form-row">
      <div className="form-row-left">
        <div className="form-label">{label}</div>
        {desc && <div className="form-desc">{desc}</div>}
      </div>
      <div className="form-row-right">
        <label className="switch">
          <input type="checkbox" checked={value} onChange={handleChange} />
          <span className="switch-slider" />
        </label>
      </div>
    </div>
  );
}

/* ── Text / Number Input ──────────────────────────────────────── */
interface InputProps extends BaseProps {
  type?: "text" | "number";
  step?: string | number;
  width?: string;
  placeholder?: string;
  suffix?: string;
}
export function InputField({ label, desc, keyPath, config, onPatch, type = "text", step, width, placeholder, suffix }: InputProps) {
  const raw = getNestedValue(config, keyPath);
  const prevRef = useRef(String(raw ?? ""));
  const localRef = useRef(String(raw ?? ""));

  const configStr = String(raw ?? "");
  if (configStr !== prevRef.current) {
    prevRef.current = configStr;
    localRef.current = configStr;
  }

  const commit = useCallback(async (currentValue: string) => {
    const trimmed = currentValue.trim();
    if (trimmed === String(raw ?? "")) return;
    let val: unknown = trimmed;
    if (type === "number") {
      const n = Number(trimmed);
      if (!isNaN(n)) val = n; else return;
    }
    await onPatch(keyPath, val);
  }, [raw, type, keyPath, onPatch]);

  return (
    <div className="form-row">
      <div className="form-row-left">
        <div className="form-label">{label}</div>
        {desc && <div className="form-desc">{desc}</div>}
      </div>
      <div className="form-row-right flex items-center gap-2">
        {suffix && <span className="text-xs text-muted">{suffix}</span>}
        <input
          type={type}
          step={step}
          className={width === "sm" ? "input-sm" : width === "lg" ? "input-lg" : "input-md"}
          defaultValue={configStr}
          key={configStr}
          placeholder={placeholder}
          onBlur={(e) => void commit(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void commit((e.target as HTMLInputElement).value); }}
        />
      </div>
    </div>
  );
}

/* ── Select / Dropdown ────────────────────────────────────────── */
/** Human-readable label for a raw option value: underscores become spaces
 *  and words are title-cased; all-caps tokens (ATM/OTM/ITM/IOC) stay as-is.
 *  Display-only — the raw value is what gets saved. */
export function prettyOption(value: string): string {
  if (!value) return value;
  if (/^[A-Z0-9]+$/.test(value)) return value;
  return value
    .split(/[_\s]+/)
    .map((w) => (/^[A-Z0-9]+$/.test(w) ? w : w.charAt(0).toUpperCase() + w.slice(1)))
    .join(" ");
}

interface SelectProps extends BaseProps {
  options: string[];
  width?: string;
  /** Optional explicit display labels per raw value (falls back to prettyOption). */
  optionLabels?: Record<string, string>;
}
export function SelectField({ label, desc, keyPath, config, onPatch, options, width, optionLabels }: SelectProps) {
  const value = String(getNestedValue(config, keyPath) ?? options[0] ?? "");

  const handleChange = useCallback(async (e: React.ChangeEvent<HTMLSelectElement>) => {
    await onPatch(keyPath, e.target.value);
  }, [keyPath, onPatch]);

  return (
    <div className="form-row">
      <div className="form-row-left">
        <div className="form-label">{label}</div>
        {desc && <div className="form-desc">{desc}</div>}
      </div>
      <div className="form-row-right">
        <select
          className={width === "sm" ? "input-sm" : width === "lg" ? "input-lg" : "input-md"}
          value={value}
          onChange={handleChange}
        >
          {options.map((o) => <option key={o} value={o}>{optionLabels?.[o] ?? prettyOption(o)}</option>)}
        </select>
      </div>
    </div>
  );
}

/* ── Section Header ───────────────────────────────────────────── */
export function FormSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="section-title">{title}</div>
      {children}
    </div>
  );
}

/* ── SVG Eye Icons ────────────────────────────────────────────── */
function EyeOpen() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}
function EyeClosed() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
      <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
      <line x1="1" y1="1" x2="23" y2="23" />
    </svg>
  );
}

/* ── Password Field (with eye toggle) ─────────────────────────── */
interface PasswordProps extends BaseProps {
  width?: string;
}
export function PasswordField({ label, desc, keyPath, config, onPatch, width }: PasswordProps) {
  const raw = getNestedValue(config, keyPath);
  const configStr = String(raw ?? "");

  const commit = useCallback(async (currentValue: string) => {
    const trimmed = currentValue.trim();
    if (trimmed === String(raw ?? "")) return;
    await onPatch(keyPath, trimmed);
  }, [raw, keyPath, onPatch]);

  return (
    <div className="form-row">
      <div className="form-row-left">
        <div className="form-label">{label}</div>
        {desc && <div className="form-desc">{desc}</div>}
      </div>
      <div className="form-row-right">
        <PasswordInput
          configStr={configStr}
          width={width}
          onCommit={commit}
        />
      </div>
    </div>
  );
}

/* ── Password Input (internal — keeps revealed state) ──────────── */
import { useState } from "react";

function PasswordInput({ configStr, width, onCommit }: { configStr: string; width?: string; onCommit: (v: string) => Promise<void> }) {
  const [revealed, setRevealed] = useState(false);

  return (
    <div className="cred-field">
      <input
        type={revealed ? "text" : "password"}
        className={width === "lg" ? "input-lg" : "input-md"}
        defaultValue={configStr}
        key={configStr}
        onBlur={(e) => void onCommit(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") void onCommit((e.target as HTMLInputElement).value); }}
      />
      <button type="button" className="cred-reveal" onClick={() => setRevealed(!revealed)} title={revealed ? "Hide" : "Show"}>
        {revealed ? <EyeClosed /> : <EyeOpen />}
      </button>
    </div>
  );
}
