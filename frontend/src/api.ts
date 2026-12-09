// Typed client for the FastAPI backend (see api/main.py)

export type Settings = {
  k: number;
  search_type: "mmr" | "similarity";
  use_filters: boolean;
  translate: boolean;
  grounded: boolean;
};

export type Table = { columns: string[]; rows: (string | number | null)[][] };

export type Source = {
  id: number;
  text: string;
  score: number;
  category: string | null;
  customer_state: string | null;
  is_late: number | null;
  review_date: string | null;
};

export type AskResponse = {
  route: "sql" | "docs" | "both";
  answer: string;
  sql: string | null;
  sql_error: string | null;
  table: Table | null;
  sources: Source[];
  search_plan: Record<string, unknown> | null;
  seconds: number;
};

export const DEFAULT_SETTINGS: Settings = {
  k: 6,
  search_type: "mmr",
  use_filters: true,
  translate: true,
  grounded: true,
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  ask: (question: string, settings: Settings) =>
    request<AskResponse>("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, settings }),
    }),
  examples: () => request<string[]>("/api/examples"),
  kpi: (name: string) => request<Table>(`/api/kpis/${name}`),
};

/** Turn {columns, rows} into a list of objects, which charts expect. */
export function toRecords(t: Table): Record<string, string | number | null>[] {
  return t.rows.map((row) => Object.fromEntries(t.columns.map((c, i) => [c, row[i]])));
}
