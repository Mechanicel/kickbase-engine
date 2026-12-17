export const money = (v: number | null | undefined) =>
  v == null ? "–" : `${(v / 1_000_000).toFixed(2)} M`;

export const pct = (v: number | null | undefined) =>
  v == null ? "–" : `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)} %`;

export const change = (v: number | null | undefined) =>
  v == null ? "–" : `${v > 0 ? "+" : ""}${Math.round(v / 1000)} k`;

// Position codes as seen in the API (1..4); the mapping is an assumption.
export const POSITION: Record<number, string> = { 1: "GK", 2: "DEF", 3: "MID", 4: "FWD" };

export const timeLeft = (iso: string) => {
  const ms = new Date(iso).getTime() - Date.now();
  if (ms <= 0) return "expired";
  const h = Math.floor(ms / 3_600_000);
  return h >= 24 ? `${Math.floor(h / 24)} d ${h % 24} h` : `${h} h ${Math.floor((ms % 3_600_000) / 60_000)} min`;
};
