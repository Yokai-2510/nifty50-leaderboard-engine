import { useEffect, useMemo, useState } from "react";

interface JsonEditorProps {
  title: string;
  value: Record<string, unknown> | null;
  loading: boolean;
  onReload: () => Promise<void>;
  onSave: (next: Record<string, unknown>) => Promise<void>;
}

export function JsonEditor({ title, value, loading, onReload, onSave }: JsonEditorProps) {
  const [text, setText] = useState("{}");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const payload = value ?? {};
    setText(JSON.stringify(payload, null, 2));
    setError(null);
  }, [value]);

  const parsed = useMemo(() => {
    try {
      return JSON.parse(text) as Record<string, unknown>;
    } catch {
      return null;
    }
  }, [text]);

  async function handleSave() {
    if (!parsed) {
      setError("Invalid JSON. Fix format before saving.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onSave(parsed);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="panel">
      <div className="panel-head">
        <h3>{title}</h3>
        <div className="row-actions">
          <button type="button" className="btn ghost" onClick={() => void onReload()} disabled={loading}>
            Reload
          </button>
          <button type="button" className="btn primary" onClick={() => void handleSave()} disabled={saving}>
            {saving ? "Saving..." : "Save"}
          </button>
        </div>
      </div>

      <textarea
        className="json-editor"
        value={text}
        onChange={(event) => setText(event.target.value)}
        spellCheck={false}
      />

      <div className="panel-foot">
        <span>{parsed ? "JSON valid" : "JSON invalid"}</span>
        {error ? <span className="danger-text">{error}</span> : null}
      </div>
    </section>
  );
}

