interface LoadingScreenProps {
  progress: number;
  statusText: string;
}

export function LoadingScreen({ progress, statusText }: LoadingScreenProps) {
  return (
    <div className="loading-screen">
      <div className="loading-content">
        <div className="brand-mark loading-brand-mark">OT</div>
        <h1 className="loading-title">Obsidian Trading Terminal</h1>
        <div className="progress-bar">
          <div
            className="progress-fill"
            style={{ width: `${Math.min(100, Math.max(0, progress))}%` }}
          />
        </div>
        <p className="loading-status">{statusText}</p>
      </div>
    </div>
  );
}
