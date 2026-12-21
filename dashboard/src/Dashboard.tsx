import { useEffect, useState } from "react";
import {
  api,
  type History,
  type LeagueManager,
  type Listing,
  type Me,
  type Performance,
  type LineupSuggestion,
  type Recommendation,
  type SquadPlayer,
  type Trading,
} from "./api";
import { change, money, pct, POSITION, timeLeft } from "./format";
import LineChart from "./LineChart";
import WealthView from "./Wealth";

type Tab = "tips" | "wealth" | "squad" | "market" | "league";
const TABS: Tab[] = ["tips", "wealth", "squad", "market", "league"];
const TAB_LABEL: Record<Tab, string> = {
  tips: "Recommendations",
  wealth: "Wealth",
  squad: "My squad",
  market: "Market",
  league: "League",
};

function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setData(null);
    setError("");
    load()
      .then((d) => live && setData(d))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, error };
}

const trendClass = (v: number | null) => (v == null || v === 0 ? "" : v > 0 ? "up" : "down");

export default function Dashboard({ me, onLogout }: { me: Me; onLogout: () => void }) {
  const [tab, setTab] = useState<Tab>("tips");
  const [selected, setSelected] = useState<{ id: string; name: string } | null>(null);

  return (
    <div className="app">
      <header>
        <h1>Kickbase Engine</h1>
        <nav>
          {TABS.map((t) => (
            <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>
              {TAB_LABEL[t]}
            </button>
          ))}
        </nav>
        <div className="user">
          <span>
            {me.name} · budget {money(me.budget)}
          </span>
          <button onClick={onLogout}>Sign out</button>
        </div>
      </header>
      <main>
        {tab === "tips" && <Tips onSelect={setSelected} />}
        {tab === "wealth" && <Wealth />}
        {tab === "squad" && <Squad onSelect={setSelected} />}
        {tab === "market" && <Market onSelect={setSelected} />}
        {tab === "league" && <League />}
        {selected && <PlayerPanel id={selected.id} name={selected.name} onClose={() => setSelected(null)} />}
      </main>
    </div>
  );
}

function TipList({
  title,
  empty,
  items,
  onSelect,
}: {
  title: string;
  empty: string;
  items: Recommendation[];
  onSelect: (p: { id: string; name: string }) => void;
}) {
  return (
    <section>
      <h2>{title}</h2>
      {items.length === 0 ? (
        <p className="muted">{empty}</p>
      ) : (
        <ul className="tips">
          {items.map((r) => (
            <li key={r.player_id} onClick={() => onSelect({ id: r.player_id, name: r.name })}>
              <strong>{r.name}</strong>
              <span className={trendClass(r.pred_3d)}>{pct(r.pred_3d)} in 3 days</span>
              <span className="muted">{money(r.price)}</span>
              {r.bid != null && (
                <p className="bid">
                  Bid <strong>{money(r.bid)}</strong> ({pct(r.bid_buffer)} on the asking price) · expected net gain{" "}
                  {money(r.expected_net_gain)}
                  {r.expires_at ? ` · offer ends in ${timeLeft(r.expires_at)}` : ""}
                </p>
              )}
              <p className="muted small">{r.rationale}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Lineup({ lineup }: { lineup: LineupSuggestion | null }) {
  if (!lineup) return null;
  return (
    <section>
      <h2>Lineup</h2>
      <p className="muted small">{lineup.rationale}</p>
      <table>
        <thead>
          <tr>
            <th>Slot</th>
            <th>Pos</th>
            <th>Player</th>
            <th className="num">Expected points</th>
          </tr>
        </thead>
        <tbody>
          {lineup.players.map((p) => (
            <tr key={p.player_id}>
              <td>{p.slot}</td>
              <td>{POSITION[p.position] ?? p.position}</td>
              <td>{p.name}</td>
              <td className="num">{p.expected_points}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">
        Formation {lineup.formation}, about {lineup.expected_total} expected points.
        {lineup.current_formation && ` Currently ${lineup.current_formation} with ${lineup.current_total}.`} Injured
        players and players without a game count as 0. You still set the lineup in the Kickbase app.
      </p>
    </section>
  );
}

function Track({ data }: { data: Performance | null }) {
  const h = data?.["3"]?.buy.n || data?.["3"]?.sell.n ? "3" : "1";
  const p = data?.[h];
  if (!p || (!p.buy.n && !p.sell.n))
    return <p className="muted small">Track record: nothing to check yet, results appear one day after a suggestion.</p>;
  return (
    <section>
      <h2>
        Track record after {h} {h === "1" ? "day" : "days"}
      </h2>
      <p className="muted small">
        Buy: {p.buy.right} of {p.buy.n} players rose
        {p.buy.money != null && `, result at the suggested bids ${money(p.buy.money)}`}. Sell: {p.sell.right} of{" "}
        {p.sell.n} players fell{p.sell.money != null && `, losses avoided ${money(p.sell.money)}`}.
        {p.bids.contested > 0 &&
          ` Of ${p.bids.contested} players someone else bought, the suggested bid would have won ${p.bids.would_have_won}.`}
      </p>
    </section>
  );
}

function TradingPlan() {
  const [data, setData] = useState<Trading | null>(null);
  const [error, setError] = useState("");
  const [asking, setAsking] = useState<"trade" | "lineup" | null>(null);
  const load = () =>
    api
      .trading()
      .then(setData)
      .catch((e: Error) => setError(e.message));
  useEffect(() => {
    void load();
  }, []);
  if (error) return <p className="error">{error}</p>;
  if (!data) return null;
  const change = async (call: () => Promise<Trading>) => {
    try {
      await call();
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const rows = data.actions ?? [];
  const budget = rows[0]?.budget_after_plan;
  return (
    <section>
      <h2>{data.mode === "live" ? "Trading plan (LIVE: trades are sent)" : "Trading plan (nothing is sent)"}</h2>
      <div className="switches">
        <label>
          <input
            type="checkbox"
            checked={data.auto_trade_enabled}
            onChange={(e) => (e.target.checked ? setAsking("trade") : void change(() => api.setAutoTrade(false)))}
          />
          My automatic trading
        </label>
        <label>
          <input
            type="checkbox"
            checked={data.auto_lineup_enabled}
            onChange={(e) => (e.target.checked ? setAsking("lineup") : void change(() => api.setAutoLineup(false)))}
          />
          Set my lineup before matchdays
        </label>
        <button onClick={() => change(() => api.setPaused(!data.paused))}>
          {data.paused ? "Resume trading for everyone" : "Stop all trading"}
        </button>
      </div>
      {asking && (
        <div className="consent">
          <p>
            {asking === "trade"
              ? "With this switch on, the engine bids for and sells players on its own, without asking again. Sales cannot be undone."
              : "With this switch on, the engine replaces your lineup with its suggestion about 30 minutes before a matchday starts."}{" "}
            The Kickbase terms forbid software that plays in place of the player: your account can be blocked,
            without refund. The forecasts are not yet proven.
          </p>
          <button
            onClick={() => {
              const kind = asking;
              setAsking(null);
              void change(() => (kind === "trade" ? api.setAutoTrade(true) : api.setAutoLineup(true)));
            }}
          >
            I accept the risk, switch on
          </button>
          <button onClick={() => setAsking(null)}>Cancel</button>
        </div>
      )}
      {data.blockers.length > 0 && <p className="muted small">No real trade happens: {data.blockers.join("; ")}.</p>}
      {data.lineup_blockers.length > 0 && (
        <p className="muted small">The lineup is not set automatically: {data.lineup_blockers.join("; ")}.</p>
      )}
      {rows.length === 0 ? (
        <p className="muted">Nothing worth doing in the latest plan.</p>
      ) : (
        <>
          <p className="muted small">
            Plan of {data.day}: {rows[0].note}
            {budget != null && `. Budget afterwards if all bids win: ${money(budget)}`}
            {rows[0].budget_stale && " (budget is out of date, sign in again)"}
          </p>
          <ul className="tips">
            {rows.map((r) => (
              <li key={`${r.kind}-${r.player_id}`}>
                <strong>
                  {r.kind === "buy" ? "Bid on" : r.kind === "sell" ? "Sell" : "Withdraw bid on"} {r.name}
                </strong>
                <span>{money(r.amount)}</span>
                <span className="muted">gain {money(r.expected_gain)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Tips({ onSelect }: { onSelect: (p: { id: string; name: string }) => void }) {
  const tips = useLoad(() => api.recommendations(), []);
  const quality = useLoad(() => api.quality(), []);
  const track = useLoad(() => api.performance(), []);
  if (tips.error) return <p className="error">{tips.error}</p>;
  if (!tips.data) return <p className="muted">Loading…</p>;
  const q = quality.data?.horizons["3"];
  return (
    <div className="tips-page">
      <p className="muted">
        {tips.data.day ? `Recommendations of ${tips.data.day}.` : "No recommendations yet."} Simple trend rule: the
        latest daily change of the market value is carried forward. Suggestions only; nothing is bought or sold
        automatically.
      </p>
      <TipList
        title="Buy"
        empty="No player on the market is both affordable for your budget and forecast to rise clearly."
        items={tips.data.buy}
        onSelect={onSelect}
      />
      <TipList
        title="Sell"
        empty="No player in your squad is forecast to fall clearly."
        items={tips.data.sell}
        onSelect={onSelect}
      />
      <Lineup lineup={tips.data.lineup} />
      <TradingPlan />
      <Track data={track.data} />
      <p className="muted small">
        Forecast quality, checked against what really happened:{" "}
        {q && q.n > 0
          ? `${q.n} forecasts so far, direction right in ${((q.direction_hit ?? 0) * 100).toFixed(0)} % of cases, mean error ${((q.mae ?? 0) * 100).toFixed(1)} percentage points (3 days).`
          : "not enough days collected yet."}
      </p>
    </div>
  );
}

function Squad({ onSelect }: { onSelect: (p: { id: string; name: string }) => void }) {
  const { data, error } = useLoad(() => api.squad(), []);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  const total = data.players.reduce((a, p) => a + p.market_value, 0);
  return (
    <section>
      <p className="muted">
        Snapshot {data.snapshot_date} · {data.players.length} players · squad value {money(total)}
      </p>
      <table>
        <thead>
          <tr>
            <th>Player</th>
            <th>Team</th>
            <th>Pos</th>
            <th className="num">Value</th>
            <th className="num">Day</th>
            <th className="num">Forecast 3 d</th>
            <th className="num">Gain/loss</th>
            <th className="num">Points</th>
            <th className="num">Avg</th>
          </tr>
        </thead>
        <tbody>
          {data.players.map((p: SquadPlayer) => (
            <tr key={p.player_id} onClick={() => onSelect({ id: p.player_id, name: p.name })}>
              <td>
                {p.name}
                {p.status !== 0 && <span className="badge">status {p.status}</span>}
              </td>
              <td>{p.team_name ?? p.team_id}</td>
              <td>{POSITION[p.position] ?? p.position}</td>
              <td className="num">{money(p.market_value)}</td>
              <td className={`num ${trendClass(p.mv_change_day)}`}>{change(p.mv_change_day)}</td>
              <td className={`num ${trendClass(p.pred_3d)}`}>{pct(p.pred_3d)}</td>
              <td className={`num ${trendClass(p.mv_gain_loss)}`}>{change(p.mv_gain_loss)}</td>
              <td className="num">{p.points}</td>
              <td className="num">{p.avg_points}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Market({ onSelect }: { onSelect: (p: { id: string; name: string }) => void }) {
  const { data, error } = useLoad(() => api.market(), []);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  return (
    <section>
      <p className="muted">
        Observed {data.fetched_at ? new Date(data.fetched_at).toLocaleString() : "–"} · {data.listings.length} players
      </p>
      <table>
        <thead>
          <tr>
            <th>Player</th>
            <th>Team</th>
            <th>Pos</th>
            <th className="num">Price</th>
            <th className="num">Value</th>
            <th className="num">Day</th>
            <th className="num">Forecast 3 d</th>
            <th className="num">Offers</th>
            <th>Expires in</th>
          </tr>
        </thead>
        <tbody>
          {data.listings.map((p: Listing) => (
            <tr key={p.player_id} onClick={() => onSelect({ id: p.player_id, name: p.name })}>
              <td>
                {p.name}
                {p.status !== 0 && <span className="badge">status {p.status}</span>}
              </td>
              <td>{p.team_name ?? p.team_id}</td>
              <td>{POSITION[p.position] ?? p.position}</td>
              <td className="num">{money(p.price)}</td>
              <td className="num">{money(p.market_value)}</td>
              <td className={`num ${trendClass(p.mv_change_day)}`}>{change(p.mv_change_day)}</td>
              <td className={`num ${trendClass(p.pred_3d)}`}>{pct(p.pred_3d)}</td>
              <td className="num">{p.offer_count}</td>
              <td>{timeLeft(p.expires_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Wealth() {
  const { data, error } = useLoad(() => api.wealth(), []);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  return <WealthView series={data.series} />;
}

function League() {
  const { data, error } = useLoad(() => api.league(), []);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  return (
    <section>
      <p className="muted">Snapshot {data.snapshot_date ?? "–"}</p>
      <table>
        <thead>
          <tr>
            <th>Manager</th>
            <th className="num">Players</th>
            <th className="num">Squad value</th>
          </tr>
        </thead>
        <tbody>
          {data.managers.map((m: LeagueManager) => (
            <tr key={m.manager_id}>
              <td>{m.name}</td>
              <td className="num">{m.players}</td>
              <td className="num">{money(m.squad_value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function PlayerPanel({ id, name, onClose }: { id: string; name: string; onClose: () => void }) {
  const { data, error } = useLoad<History>(() => api.history(id), [id]);
  return (
    <aside className="panel">
      <div className="panel-head">
        <h2>{name}</h2>
        <button onClick={onClose}>Close</button>
      </div>
      {error && <p className="error">{error}</p>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && <LineChart series={data.series} />}
    </aside>
  );
}
