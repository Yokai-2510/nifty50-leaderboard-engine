import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRuntimeActions } from "../state/RuntimeContext";
import type { LogFileMeta } from "../types";

/* ------------------------------------------------------------------
   Logs Page — Single-row controls with dropdown file selector,
   full-width log viewer below.
   ------------------------------------------------------------------ */

const LEVELS = ["ALL", "INFO", "WARN", "ERROR", "DEBUG"];

function logLineClass(line: string): string {
  const upper = line.slice(0, 120).toUpperCase();
  if (upper.includes("ERROR") || upper.includes("CRITICAL") || upper.includes("FATAL")) return "log-line log-line-error";
  if (upper.includes("WARN")) return "log-line log-line-warn";
  if (upper.includes("DEBUG") || upper.includes("TRACE")) return "log-line log-line-debug";
  if (upper.includes("INFO")) return "log-line log-line-info";
  return "log-line";
}

export function LogsPage() {
  const actions = useRuntimeActions();
  const [files, setFiles] = useState<LogFileMeta[]>([]);
  const [selectedPath, setSelectedPath] = useState("");
  const [content, setContent] = useState<string[]>([]);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [loadingContent, setLoadingContent] = useState(false);
  const [level, setLevel] = useState("ALL");
  const [search, setSearch] = useState("");
  const [tags, setTags] = useState("");

  const loadedRef = useRef(false);

  const loadFiles = useCallback(async () => {
    setLoadingFiles(true);
    const list = await actions.loadLogFiles();
    setFiles(list);
    setSelectedPath((prev) => prev || list[0]?.path || "");
    setLoadingFiles(false);
  }, [actions]);

  useEffect(() => {
    if (!loadedRef.current) {
      loadedRef.current = true;
      void loadFiles();
    }
  }, [loadFiles]);

  const loadContent = useCallback(async () => {
    if (!selectedPath) return;
    setLoadingContent(true);
    const lines = await actions.loadLogContent(selectedPath, level, search, tags);
    setContent(lines);
    setLoadingContent(false);
  }, [actions, selectedPath, level, search, tags]);

  useEffect(() => {
    if (selectedPath) void loadContent();
  }, [selectedPath, level, loadContent]);

  const selectedMeta = useMemo(
    () => files.find((item) => item.path === selectedPath) ?? null,
    [files, selectedPath],
  );

  return (
    <div className="page-stack">

      {/* -- Single-row filters with dropdown file selector ------ */}
      <div className="filters">
        <label>
          Log
          {loadingFiles ? (
            <span className="text-muted text-xs" style={{ padding: "6px 8px" }}>Loading...</span>
          ) : (
            <select value={selectedPath} onChange={(e) => setSelectedPath(e.target.value)} style={{ minWidth: 180 }}>
              {files.length === 0 ? <option value="">No log files</option> : null}
              {files.map((file) => (
                <option key={file.path} value={file.path}>
                  {file.name} ({file.size_str})
                </option>
              ))}
            </select>
          )}
        </label>
        <label>
          Level
          <select value={level} onChange={(e) => setLevel(e.target.value)}>
            {LEVELS.map((option) => (
              <option key={option} value={option}>{option}</option>
            ))}
          </select>
        </label>
        <label>
          Search
          <input
            className="filter-search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter text..."
          />
        </label>
        <label>
          Tags
          <input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="SYS,STRAT" />
        </label>
        <button type="button" className="btn primary sm" onClick={() => void loadContent()} style={{ padding: "7px 18px", fontSize: 13, alignSelf: "flex-end" }}>
          Apply
        </button>
        {selectedMeta ? (
          <span className="text-muted text-xs" style={{ marginLeft: "auto", alignSelf: "center" }}>
            {selectedMeta.name}
          </span>
        ) : null}
      </div>

      {/* -- Log Viewer (full width) ----------------------------- */}
      <pre className="log-viewer" style={{ flex: 1, minHeight: 400 }}>
        {loadingContent
          ? "Loading..."
          : content.length === 0
            ? "No log lines"
            : content.map((line, i) => (
                <div key={i} className={logLineClass(line)}>{line}</div>
              ))}
      </pre>

    </div>
  );
}
