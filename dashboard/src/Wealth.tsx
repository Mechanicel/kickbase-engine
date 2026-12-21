import { useState, type KeyboardEvent, type PointerEvent } from "react";
import type { WealthPoint } from "./api";
import { money } from "./format";

const W = 720;
const H = 280;
const PAD = { l: 64, r: 84, t: 18, b: 30 };
const DAY_MS = 86_400_000;

const dayNumber = (iso: string) => Date.parse(`${iso}T00:00:00Z`) / DAY_MS;
const shortDay = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
// a real minus sign, so that negative and positive amounts line up
const amount = (v: number) => money(v).replace("-", "−");
const signed = (v: number) => `${v > 0 ? "+" : ""}${amount(v)}`;

/** A round step (1, 2 or 5 times a power of ten) that gives about `target` ticks. */
function niceStep(span: number, target = 4): number {
  const raw = Math.max(span, 1) / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const n = raw / mag;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * mag;
}

function axisMoney(v: number, step: number): string {
  const digits = step >= 1_000_000 ? 0 : step >= 100_000 ? 1 : 2;
  return `${(v / 1_000_000).toFixed(digits)} M`;
}

function Delta({ value, label }: { value: number; label: string }) {
  const cls = value > 0 ? "up" : value < 0 ? "down" : "muted";
  return (
    <span className="delta">
      <span className={cls}>
        {value > 0 ? "▲" : value < 0 ? "▼" : "•"} {signed(value)}
      </span>{" "}
      <span className="muted">{label}</span>
    </span>
  );
}

function WealthChart({ series }: { series: WealthPoint[] }) {
  const [active, setActive] = useState<number | null>(null);
  const days = series.map((p) => dayNumber(p.day));
  const d0 = days[0];
  const dSpan = days[days.length - 1] - d0 || 1;
  const values = series.map((p) => p.wealth);
  const step = niceStep(Math.max(...values) - Math.min(...values));
  const lo = Math.floor(Math.min(...values) / step) * step;
  const hi = Math.ceil(Math.max(...values) / step) * step || lo + step;
  const ticks: number[] = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(v);
  const x = (i: number) => PAD.l + ((days[i] - d0) / dSpan) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - (v - lo) / (hi - lo || 1)) * (H - PAD.t - PAD.b);
  const path = series.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.wealth).toFixed(1)}`).join(" ");
  const every = Math.ceil(series.length / 6);
  const last = series.length - 1;
  const labelled = series.map((_, i) => i).filter((i) => i === last || (i % every === 0 && last - i >= every));

  const nearest = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    let best = 0;
    for (let i = 1; i < series.length; i++) if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i;
    setActive(best);
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const from = active ?? last;
    const to =
      e.key === "ArrowLeft" ? from - 1 : e.key === "ArrowRight" ? from + 1 : e.key === "Home" ? 0 : e.key === "End" ? last : null;
    if (e.key === "Escape") setActive(null);
    if (to === null) return;
    e.preventDefault();
    setActive(Math.min(last, Math.max(0, to)));
  };

  const point = active === null ? null : series[active];
  const leftSide = active !== null && x(active) > W * 0.6;
  return (
    <div
      className="viz"
      tabIndex={0}
      role="group"
      aria-label={`Wealth per day from ${shortDay(series[0].day)} to ${shortDay(series[last].day)}. Use the arrow keys to read single days.`}
      onKeyDown={onKey}
      onFocus={() => setActive((a) => a ?? last)}
      onBlur={() => setActive(null)}
    >
      <svg viewBox={`0 0 ${W} ${H}`} className="chart" onPointerMove={nearest} onPointerLeave={() => setActive(null)}>
        {ticks.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} className="grid" />
            <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end" className="axis">
              {axisMoney(v, step)}
            </text>
          </g>
        ))}
        {labelled.map((i) => (
          <text key={i} x={x(i)} y={H - 8} textAnchor="middle" className="axis">
            {shortDay(series[i].day)}
          </text>
        ))}
        {active !== null && <line x1={x(active)} x2={x(active)} y1={PAD.t} y2={H - PAD.b} className="crosshair" />}
        <path d={path} className="series" fill="none" />
        <circle cx={x(last)} cy={y(series[last].wealth)} r={4} className="dot" />
        <text x={x(last) + 10} y={y(series[last].wealth) + 4} className="end-label">
          {amount(series[last].wealth)}
        </text>
        {active !== null && active !== last && <circle cx={x(active)} cy={y(series[active].wealth)} r={4} className="dot" />}
      </svg>
      {point && active !== null && (
        <div
          className={`tooltip${leftSide ? " left" : ""}`}
          style={{ left: `${(x(active) / W) * 100}%`, top: `${(y(point.wealth) / H) * 100}%` }}
        >
          <div className="muted small">{shortDay(point.day)}</div>
          <div className="tip-main">
            <span className="key" /> <strong>{amount(point.wealth)}</strong> <span className="muted">wealth</span>
          </div>
          <div className="small">
            <strong>{amount(point.budget)}</strong> <span className="muted">budget</span>
          </div>
          <div className="small">
            <strong>{amount(point.squad_value)}</strong>{" "}
            <span className="muted">
              squad, {point.players} {point.players === 1 ? "player" : "players"}
            </span>
          </div>
        </div>
      )}
    </div>
  );
}

function WealthTable({ series }: { series: WealthPoint[] }) {
  const rows = series.map((p, i) => ({ ...p, change: i ? p.wealth - series[i - 1].wealth : null })).reverse();
  return (
    <table className="plain">
      <thead>
        <tr>
          <th>Day</th>
          <th className="num">Budget</th>
          <th className="num">Squad value</th>
          <th className="num">Players</th>
          <th className="num">Wealth</th>
          <th className="num">Change</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((p) => (
          <tr key={p.day}>
            <td>{p.day}</td>
            <td className="num">{amount(p.budget)}</td>
            <td className="num">{amount(p.squad_value)}</td>
            <td className="num">{p.players}</td>
            <td className="num">{amount(p.wealth)}</td>
            <td className="num">{p.change === null ? "–" : signed(p.change)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function WealthView({ series }: { series: WealthPoint[] }) {
  const [table, setTable] = useState(false);
  if (series.length === 0) return <p className="muted">No data yet. The first point appears after the next run.</p>;
  const first = series[0];
  const now = series[series.length - 1];
  const before = series.length > 1 ? series[series.length - 2] : null;
  return (
    <section className="wealth">
      <div className="hero">
        <div className="muted small">Wealth</div>
        <div className="hero-value">{amount(now.wealth)}</div>
        {before && <Delta value={now.wealth - first.wealth} label={`since ${shortDay(first.day)}`} />}
      </div>
      <div className="tiles">
        <div className="tile">
          <div className="muted small">Budget</div>
          <div className="tile-value">{amount(now.budget)}</div>
        </div>
        <div className="tile">
          <div className="muted small">Squad value</div>
          <div className="tile-value">{amount(now.squad_value)}</div>
          <div className="muted small">
            {now.players} {now.players === 1 ? "player" : "players"}
          </div>
        </div>
        {before && (
          <div className="tile">
            <div className="muted small">Last change</div>
            <div className="tile-value">{signed(now.wealth - before.wealth)}</div>
            <div className="muted small">
              {shortDay(before.day)} to {shortDay(now.day)}
            </div>
          </div>
        )}
      </div>
      <div className="chart-head">
        <h2>Wealth per day</h2>
        <button className={table ? "active" : ""} aria-pressed={table} onClick={() => setTable(!table)}>
          Table
        </button>
      </div>
      {series.length < 2 ? <p className="muted">One day so far. The curve starts with the second.</p> : <WealthChart series={series} />}
      {table && <WealthTable series={series} />}
      <p className="muted small">
        Budget plus the market value of the squad, as read by the last run of each day. Money in open bids still counts as
        budget until a bid is won. Daily bonuses are included.
      </p>
    </section>
  );
}
