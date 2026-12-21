export interface Me {
  manager_id: string;
  name: string;
  budget: number | null;
  credentials_stored: boolean;
  auto_trade_enabled: boolean;
}
export interface PlayerRow {
  player_id: string;
  name: string;
  team_id: string;
  team_name: string | null;
  position: number;
  status: number;
  market_value: number;
  mv_change_day: number | null;
  pred_1d: number | null;
  pred_3d: number | null;
}
export interface SquadPlayer extends PlayerRow {
  points: number;
  avg_points: number;
  mv_gain_loss: number | null;
}
export interface Listing extends PlayerRow {
  price: number;
  expires_at: string;
  offer_count: number;
}
export interface LeagueManager {
  manager_id: string;
  name: string;
  players: number;
  squad_value: number;
}
export interface Recommendation {
  player_id: string;
  name: string;
  rationale: string;
  price: number;
  pred_1d: number;
  pred_3d: number;
  expected_gain: number;
  bid?: number;
  bid_buffer?: number;
  expected_net_gain?: number;
  expires_at?: string;
}
export interface LineupSlot {
  player_id: string;
  name: string;
  position: number;
  expected_points: number;
  slot: number;
}
export interface LineupSuggestion {
  formation: string;
  players: LineupSlot[];
  expected_total: number;
  current_formation: string | null;
  current_total: number | null;
  gain: number;
  changed: boolean;
  rationale: string;
}
export interface Recommendations {
  day: string | null;
  buy: Recommendation[];
  sell: Recommendation[];
  lineup: LineupSuggestion | null;
}
export interface Quality {
  model: string;
  horizons: Record<string, { n: number; direction_hit: number | null; mae: number | null }>;
}
export interface Tally {
  n: number;
  right: number;
  money: number | null;
}
export type Performance = Record<string, { buy: Tally; sell: Tally; bids: { contested: number; would_have_won: number } }>;
export interface TradeRow {
  player_id: string;
  name: string;
  kind: "buy" | "sell" | "withdraw";
  amount: number;
  expected_gain: number;
  budget_after_plan: number | null;
  budget_stale: boolean | null;
  note: string | null;
}
export interface Trading {
  day?: string | null;
  actions?: TradeRow[];
  auto_trade_enabled: boolean;
  paused: boolean;
  mode: string;
  blockers: string[];
  auto_lineup_enabled: boolean;
  lineup_blockers: string[];
}
export interface WealthPoint {
  day: string;
  budget: number;
  squad_value: number;
  players: number;
  wealth: number;
}
export interface History {
  name: string;
  series: { day: string; market_value: number }[];
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* keep status text */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  me: () => request<Me>("/api/me"),
  login: (email: string, password: string, remember: boolean) =>
    request<{ name: string }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password, remember }),
    }),
  logout: () => request<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),
  squad: (managerId?: string) =>
    request<{ snapshot_date: string; players: SquadPlayer[] }>(
      "/api/squad" + (managerId ? `?manager_id=${managerId}` : ""),
    ),
  market: () => request<{ fetched_at: string | null; listings: Listing[] }>("/api/market"),
  league: () =>
    request<{ snapshot_date: string | null; managers: LeagueManager[] }>("/api/league"),
  recommendations: () => request<Recommendations>("/api/recommendations"),
  performance: () => request<Performance>("/api/performance"),
  trading: () => request<Trading>("/api/trading"),
  setAutoTrade: (enabled: boolean) =>
    request<Trading>("/api/trading/enabled", {
      method: "POST",
      body: JSON.stringify({ enabled, accept_risk: enabled }),
    }),
  setAutoLineup: (enabled: boolean) =>
    request<Trading>("/api/trading/lineup", {
      method: "POST",
      body: JSON.stringify({ enabled, accept_risk: enabled }),
    }),
  setPaused: (paused: boolean) =>
    request<Trading>("/api/trading/pause", { method: "POST", body: JSON.stringify({ paused }) }),
  quality: () => request<Quality>("/api/model-quality"),
  wealth: () => request<{ series: WealthPoint[] }>("/api/wealth"),
  history: (id: string, days = 92) => request<History>(`/api/players/${id}/history?days=${days}`),
};
