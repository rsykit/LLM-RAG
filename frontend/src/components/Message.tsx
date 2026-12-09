import Markdown from "react-markdown";
import type { AskResponse, Source, Table } from "../api";

const ROUTE_LABEL = { sql: "SQL", docs: "Reviews (RAG)", both: "SQL + Reviews" } as const;

function Stars({ score }: { score: number }) {
  return (
    <span className="stars" aria-label={`${score} out of 5 stars`}>
      {"★".repeat(score)}
      <span className="dim">{"★".repeat(5 - score)}</span>
    </span>
  );
}

function formatCell(v: string | number | null) {
  if (v === null) return "—";
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 3 });
  return v;
}

function ResultTable({ table }: { table: Table }) {
  if (table.rows.length === 0) return <p className="muted">No rows returned.</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>{table.columns.map((c) => <th key={c}>{c}</th>)}</tr>
        </thead>
        <tbody>
          {table.rows.slice(0, 50).map((row, i) => (
            <tr key={i}>
              {row.map((v, j) => (
                <td key={j} className={typeof v === "number" ? "num" : undefined}>{formatCell(v)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SourceCard({ s }: { s: Source }) {
  return (
    <li className="source">
      <div className="source-meta">
        <span className="cite">[{s.id}]</span>
        <Stars score={s.score} />
        {s.category && <span className="tag">{s.category}</span>}
        {s.customer_state && <span className="tag">{s.customer_state}</span>}
        {s.is_late === 1 && <span className="tag warn">late delivery</span>}
      </div>
      <p>{s.text}</p>
    </li>
  );
}

export default function Message({ res }: { res: AskResponse }) {
  return (
    <div className="bubble assistant">
      <div className="meta">
        <span className={`route route-${res.route}`}>{ROUTE_LABEL[res.route]}</span>
        <span className="muted">{res.seconds}s</span>
      </div>

      <div className="answer">
        <Markdown>{res.answer}</Markdown>
      </div>

      {res.sql && (
        <details className="panel">
          <summary>SQL query and result</summary>
          <pre><code>{res.sql}</code></pre>
          {res.table && <ResultTable table={res.table} />}
          {res.sql_error && <p className="error-text">{res.sql_error}</p>}
        </details>
      )}

      {res.sources.length > 0 && (
        <details className="panel">
          <summary>Sources ({res.sources.length} reviews)</summary>
          {res.search_plan && (
            <p className="muted small">
              Search plan:{" "}
              {Object.entries(res.search_plan).map(([k, v]) => `${k}=${String(v)}`).join(" · ")}
            </p>
          )}
          <ul className="sources">
            {res.sources.map((s) => <SourceCard key={s.id} s={s} />)}
          </ul>
        </details>
      )}
    </div>
  );
}
