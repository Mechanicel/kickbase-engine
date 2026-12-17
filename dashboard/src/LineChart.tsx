import { money } from "./format";

interface Point {
  day: string;
  market_value: number;
}

export default function LineChart({ series }: { series: Point[] }) {
  if (series.length < 2) return <p className="muted">Not enough data yet.</p>;
  const W = 640;
  const H = 220;
  const pad = { l: 56, r: 12, t: 12, b: 24 };
  const values = series.map((p) => p.market_value);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const x = (i: number) => pad.l + (i / (series.length - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - lo) / span) * (H - pad.t - pad.b);
  const path = series.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.market_value).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Market value history">
      <text x={4} y={y(hi) + 4} className="axis">
        {money(hi)}
      </text>
      <text x={4} y={y(lo) + 4} className="axis">
        {money(lo)}
      </text>
      <text x={pad.l} y={H - 6} className="axis">
        {series[0].day}
      </text>
      <text x={W - pad.r} y={H - 6} textAnchor="end" className="axis">
        {series[series.length - 1].day}
      </text>
      <path d={path} className="line" fill="none" />
    </svg>
  );
}
