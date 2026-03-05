import { useCallback, useEffect, useMemo, useState } from "react";
import { useRuntime } from "../state/RuntimeContext";
import type { LogFileMeta } from "../types";

const LEVELS = ["ALL", "INFO", "WARN", "ERROR", "DEBUG"];

export function LogsPage() {
  const { actions } = useRuntime();
  const [files, setFiles] = useState<LogFileMeta[]>([]);
  const [selectedPath, setSelectedPath] = useState("");
  const [content, setContent] = useState<string[]>([]);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [loadingContent, setLoadingContent] = useState(false);
  const [level, setLevel] = useState("ALL");
  const [search, setSearch] = useState("");
  const [tags, setTags] = useState("");

  const loadFiles = useCallback(async () => {
    setLoadingFiles(true);
    const list = await actions.loadLogFiles();
    setFiles(list);
    setSelectedPath((prev) => prev || list[0]?.path || "");
    setLoadingFiles(false);
  }, [actions]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  async function loadContent() {
    if (!selectedPath) {
      return;
    }
    setLoadingContent(true);
    const lines = await actions.loadLogContent(selectedPath, level, search, tags);
    setContent(lines);
    setLoadingContent(false);
  }

  useEffect(() => {
    void loadContent();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedPath, level]);

  const selectedMeta = useMemo(
    () => files.find((item) => item.path === selectedPath) ?? null,
    [files, selectedPath],
  );

  return (
    <div className="page-stack">
      <section className="panel split">
        <div className="left-column">
          <div className="panel-head">
            <h3>Log Files</h3>
            <button type="button" className="btn ghost mini" onClick={() => void loadFiles()}>
              Refresh list
            </button>
          </div>
          {loadingFiles ? <p>Loading files...</p> : null}
          <div className="list-scroll">
            {files.map((file) => (
              <button
                key={file.path}
                type="button"
                className={`list-item ${file.path === selectedPath ? "selected" : ""}`}
                onClick={() => setSelectedPath(file.path)}
              >
                <strong>{file.name}</strong>
                <span>{file.size_str}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="right-column">
          <div className="panel-head">
            <h3>Log Content</h3>
            <span>{selectedMeta?.path ?? "-"}</span>
          </div>
          <div className="filters">
            <label>
              Level
              <select value={level} onChange={(e) => setLevel(e.target.value)}>
                {LEVELS.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Search
              <input value={search} onChange={(e) => setSearch(e.target.value)} />
            </label>
            <label>
              Tags
              <input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="SYS,STRAT" />
            </label>
            <button type="button" className="btn primary mini" onClick={() => void loadContent()}>
              Apply
            </button>
          </div>
          <pre className="log-viewer">{loadingContent ? "Loading..." : content.join("")}</pre>
        </div>
      </section>
    </div>
  );
}
