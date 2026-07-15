/**
 * Click-to-sort table headers, shared by every data table.
 *
 * Usage:
 *   const sort = useSort(rows, (r, k) => r[k]);          // rows: T[]
 *   <SortTh id="change_pct" sort={sort}>Change %</SortTh>
 *   ...render sort.rows...
 *
 * First click sorts DESCENDING (the usual "show me the biggest" intent),
 * second click flips ascending, third returns to the natural order.
 * Numeric-looking values compare numerically; everything else as text.
 */
import { useMemo, useState, type CSSProperties, type ReactNode } from "react";

export interface SortState<T> {
  rows: T[];
  key: string | null;
  dir: 1 | -1;
  toggle: (k: string) => void;
}

export function useSort<T>(
  input: T[],
  get: (row: T, key: string) => unknown,
): SortState<T> {
  const [key, setKey] = useState<string | null>(null);
  const [dir, setDir] = useState<1 | -1>(-1);

  const rows = useMemo(() => {
    if (!key) return input;
    const arr = [...input];
    arr.sort((a, b) => {
      const va = get(a, key);
      const vb = get(b, key);
      const aMiss = va === null || va === undefined || va === "";
      const bMiss = vb === null || vb === undefined || vb === "";
      if (aMiss && bMiss) return 0;
      if (aMiss) return 1;          // missing values always sink to the bottom
      if (bMiss) return -1;
      const na = Number(va);
      const nb = Number(vb);
      const cmp = Number.isFinite(na) && Number.isFinite(nb)
        ? na - nb
        : String(va).localeCompare(String(vb));
      return dir * cmp;
    });
    return arr;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [input, key, dir]);

  const toggle = (k: string) => {
    if (key !== k) {
      setKey(k);
      setDir(-1);
    } else if (dir === -1) {
      setDir(1);
    } else {
      setKey(null);   // third click: back to natural order
      setDir(-1);
    }
  };

  return { rows, key, dir, toggle };
}

export function SortTh<T>({ id, sort, children, style }: {
  id: string;
  sort: SortState<T>;
  children: ReactNode;
  style?: CSSProperties;
}) {
  const active = sort.key === id;
  return (
    <th
      onClick={() => sort.toggle(id)}
      title="Click to sort"
      style={{ cursor: "pointer", userSelect: "none", whiteSpace: "nowrap",
               color: active ? "var(--accent)" : undefined, ...style }}
    >
      {children}
      <span style={{ opacity: active ? 1 : 0.25, fontSize: 9, marginLeft: 4 }}>
        {active ? (sort.dir === -1 ? "▼" : "▲") : "▼"}
      </span>
    </th>
  );
}
