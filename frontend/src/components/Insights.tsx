import { useEffect, useState, type ReactNode } from "react";
import {
  Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { api, toRecords, type Table } from "../api";

type Row = Record<string, string | number | null>;

const brl = (v: number) =>
  "R$" + (v >= 1e6 ? (v / 1e6).toFixed(2) + "M" : v >= 1e3 ? (v / 1e3).toFixed(0) + "k" : v.toFixed(0));
const pct = (v: number) => (v * 100).toFixed(1) + "%";
// Short axis labels so 5 buckets fit on a phone; the tooltip shows the full name
const shortBucket = (v: string) => v.replace("On time or early", "On time").replace(" days late", "d late");

// SVG attributes can't use CSS variables (fill="var(--x)" is ignored), so
// read the actual colors from the stylesheet and re-read on theme change.
const TOKENS = ["--series-1", "--axis", "--grid", "--text-secondary", "--hover", "--surface"] as const;
type Colors = Record<(typeof TOKENS)[number], string>;

function readColors(): Colors {
  const css = getComputedStyle(document.documentElement);
  return Object.fromEntries(TOKENS.map((t) => [t, css.getPropertyValue(t).trim()])) as Colors;
}

function useChartColors(): Colors {
  const [colors, setColors] = useState(readColors);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setColors(readColors());
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);
  return colors;
}

// The tooltip is HTML, so CSS variables work there
const tooltipStyle = {
  contentStyle: {
    background: "var(--surface-raised)", border: "1px solid var(--border)",
    borderRadius: 8, color: "var(--text-primary)", fontSize: 13,
  },
  labelStyle: { color: "var(--text-secondary)" },
};

function useKpi(name: string) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [table, setTable] = useState<Table | null>(null);
  useEffect(() => {
    api.kpi(name).then((t) => { setTable(t); setRows(toRecords(t)); }).catch(() => setRows([]));
  }, [name]);
  return { rows, table };
}

/** Card with a title, the chart, and a collapsible table view of the same data. */
function ChartCard({ title, note, table, children }: {
  title: string; note?: string; table: Table | null; children: ReactNode;
}) {
  return (
    <section className="card">
      <h3>{title}</h3>
      {note && <p className="muted small">{note}</p>}
      <div className="chart">{children}</div>
      {table && (
        <details className="table-view">
          <summary>Show data</summary>
          <div className="table-wrap">
            <table>
              <thead><tr>{table.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>
                {table.rows.slice(0, 30).map((r, i) => (
                  <tr key={i}>{r.map((v, j) => <td key={j}>{v ?? "—"}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {sub && <span className="muted small">{sub}</span>}
    </div>
  );
}

export default function Insights() {
  const c = useChartColors();
  const axis = { stroke: c["--axis"], tick: { fill: c["--text-secondary"], fontSize: 12 }, tickLine: false };
  const tooltipProps = { ...tooltipStyle, cursor: { fill: c["--hover"], stroke: c["--axis"] } };
  const grid = <CartesianGrid stroke={c["--grid"]} vertical={false} />;
  const monthly = useKpi("kpi_monthly");
  const delivery = useKpi("kpi_delivery_vs_review");
  const states = useKpi("kpi_state");
  const categories = useKpi("kpi_category");

  if (!monthly.rows || !delivery.rows || !states.rows || !categories.rows) {
    return <p className="muted center">Loading insights…</p>;
  }

  // KPI tiles: totals across all months (on-time rate weighted by orders)
  const m = monthly.rows as Record<string, number>[];
  const orders = m.reduce((s, r) => s + r.orders, 0);
  const revenue = m.reduce((s, r) => s + r.revenue, 0);
  const onTime = m.reduce((s, r) => s + r.on_time_rate * r.orders, 0) / orders;
  // Months with very few orders (start/end of the dataset) make the trend noisy
  const trend = m.filter((r) => r.orders >= 100);

  const d = (delivery.rows as Record<string, number | string>[])
    .slice().sort((a, b) => Number(a.sort_order) - Number(b.sort_order));
  const onTimeScore = Number(d[0]?.avg_review_score);
  const worstLate = d.slice(1).reduce((a, b) => (Number(b.avg_review_score) < Number(a.avg_review_score) ? b : a), d[1]);

  const topStates = (states.rows as Record<string, number | string>[])
    .filter((r) => Number(r.orders) >= 300)
    .sort((a, b) => Number(b.late_rate) - Number(a.late_rate))
    .slice(0, 10);

  const topCats = (categories.rows as Record<string, number | string>[])
    .sort((a, b) => Number(b.revenue) - Number(a.revenue))
    .slice(0, 10);

  return (
    <div className="insights">
      <div className="stats">
        <Stat label="Revenue (delivered)" value={brl(revenue)} sub="Sep 2016 – Aug 2018" />
        <Stat label="Orders" value={orders.toLocaleString()} />
        <Stat label="Avg order value" value={"R$" + (revenue / orders).toFixed(2)} />
        <Stat label="On-time delivery" value={pct(onTime)} />
      </div>

      <section className="card headline">
        <p>
          On-time orders average <strong>{onTimeScore.toFixed(2)}★</strong>; orders{" "}
          {String(worstLate?.delivery_status).toLowerCase()} average{" "}
          <strong>{Number(worstLate?.avg_review_score).toFixed(2)}★</strong>. Late delivery is the
          clearest driver of bad reviews.
        </p>
      </section>

      <div className="grid-2">
        <ChartCard title="Monthly revenue" note="Months with 100+ orders" table={monthly.table}>
          <ResponsiveContainer width="100%" height={260}>
            <LineChart data={trend} margin={{ top: 8, right: 12, bottom: 0, left: 4 }}>
              {grid}
              <XAxis dataKey="month" {...axis} minTickGap={24} />
              <YAxis {...axis} tickFormatter={brl} width={64} />
              <Tooltip {...tooltipProps} formatter={(v) => [brl(Number(v)), "Revenue"]} />
              <Line dataKey="revenue" stroke={c["--series-1"]} strokeWidth={2} dot={false} isAnimationActive={false}
                activeDot={{ r: 5, stroke: c["--surface"], strokeWidth: 2 }} />
            </LineChart>
          </ResponsiveContainer>
        </ChartCard>

        <ChartCard title="Average review score by delivery timing" note="1–5 stars" table={delivery.table}>
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={d} margin={{ top: 8, right: 12, bottom: 0, left: 4 }} barCategoryGap="24%">
              {grid}
              <XAxis dataKey="delivery_status" {...axis} interval={0} tickFormatter={shortBucket} />
              <YAxis {...axis} domain={[0, 5]} ticks={[0, 1, 2, 3, 4, 5]} width={32} />
              <Tooltip {...tooltipProps}
                formatter={(v, _n, item) => [
                  `${Number(v).toFixed(2)}★ · ${Number(item.payload.orders).toLocaleString()} orders`, "Avg score"]} />
              <Bar dataKey="avg_review_score" fill={c["--series-1"]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </ChartCard>

        <ChartCard title="Late-delivery rate by customer state" note="Top 10 states with 300+ orders" table={states.table}>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={topStates} layout="vertical" margin={{ top: 4, right: 16, bottom: 0, left: 4 }} barCategoryGap="20%">
              <CartesianGrid stroke={c["--grid"]} horizontal={false} />
              <XAxis type="number" {...axis} tickFormatter={(v) => pct(Number(v))} />
              <YAxis type="category" dataKey="customer_state" {...axis} width={36} />
              <Tooltip {...tooltipProps}
                formatter={(v, _n, item) => [
                  `${pct(Number(v))} late · ${Number(item.payload.orders).toLocaleString()} orders`, "Late rate"]} />
              <Bar dataKey="late_rate" fill={c["--series-1"]} radius={[0, 4, 4, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </ChartCard>

        <section className="card">
          <h3>Top categories by revenue</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>Category</th><th className="num">Revenue</th><th className="num">Orders</th><th className="num">Avg ★</th><th className="num">Late</th></tr>
              </thead>
              <tbody>
                {topCats.map((c) => (
                  <tr key={String(c.category)}>
                    <td>{String(c.category).replaceAll("_", " ")}</td>
                    <td className="num">{brl(Number(c.revenue))}</td>
                    <td className="num">{Number(c.orders).toLocaleString()}</td>
                    <td className="num">{Number(c.avg_review_score).toFixed(2)}</td>
                    <td className="num">{pct(Number(c.late_rate))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
