import type { ReactNode } from "react";

interface StatCardProps {
  title: string;
  value: ReactNode;
  hint?: string;
  tone?: "neutral" | "good" | "warn" | "danger";
}

export function StatCard({ title, value, hint, tone = "neutral" }: StatCardProps) {
  return (
    <article className={`stat-card ${tone}`}>
      <header>{title}</header>
      <strong>{value}</strong>
      {hint ? <p>{hint}</p> : null}
    </article>
  );
}

