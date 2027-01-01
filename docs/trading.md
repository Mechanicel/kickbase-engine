# Trading: plan and automatic execution

`kb/trading/planner.py` decides which players to sell and to bid on. Nothing is sent to Kickbase; decisions are
appended to `trade_action` (never replaced) and scored later like the recommendations.

## The optimisation

A knapsack problem with side conditions. The candidates are pre-filtered (up to 12 sales and 8 bids) and every
combination is tried, so the result is exact. Score = loss avoided by sales + expected gain of bids
(x probability that the bid wins) + lineup points (only within 4 days of the matchday) - 100k per action - cost
of buying again if the squad drops below 11. A bid in the same plan counts as the replacement only if its
position raises the number of players that can be on the pitch, and only with its chance of winning (80 %).

## Rules it follows (phases before the next lock)

**Lock = first kickoff of the next matchday.** The lineup is frozen then for the whole matchday; a negative budget at
that moment means no points (Kickbase help, "Konto im Minus zum Anpfiff").

| Time to the lock | What the planner does |
|---|---|
| more than 4 days (a normal week: Fri-Mon; the whole winter break) | trades for gain. Fewer than 11 is fine. Debt up to a third of the squad value (our own cap), also without surplus players. With a full squad a weak riser gives up its place to a clearly stronger one (see below) |
| 4 to 2 days (Tue, Wed) | filling the team comes first: bids on players for the missing positions, also without a gain, only offers that end before the lock; never sells below what can play now; budget >= 0 after all bids; bids only with money that is there |
| last 2 days | budget >= 0 beats everything (selling below 11 is allowed for that), then fill the team |

- "Can play" counts fit players by position (injured or suspended ones do not count; two goalkeepers are one player on the pitch). Budget assumes all bids win; a gap
  counts as filled only by offers that end before the lock.
- No guarantee: if the market has nobody suitable, money is short or a bid loses, a slot stays empty.
- Maximum squad size: 16 (confirmed by the owner).

### A full squad: the weakest riser makes room (free phase only)

Until 1 Jan 2027 a rising player was only sold when money was missing. With 16 of 16 players, all of them rising
and money at hand, the engine could neither buy nor sell (29 Dec to 1 Jan: 21 M unused). Now, far from the lock
and with a budget that is not negative, the search may also sell a rising player so that a bid has room:

- It pays only if the bid's expected gain exceeds what the sold player was expected to gain plus two actions
  (2 x 100k). Candidates from the bench: those expected to gain the least, as many as bids have no room.
- **The best eleven (by expected points) must not get weaker.** A player of the eleven gives up its place only
  if the eleven, with the bought player in it, is expected to score at least as many points (counted as if the
  bid won).
- The sale is not sent in the planning run. It waits for its bid (`for_bid` / `needs_sale` in the rows) and goes
  out shortly before it, see "Bids are placed late". A falling player is still sold at once, and the bids that
  end first use the places that are free.
- Not in the last 4 days before a lock: there the team and the points come first.

Risk: the sale is certain, the bid is not (80 % assumed). If the bid loses, the sold player is gone.

## Bids are placed late (`kb/trading/late_bids.py`)

The runs at 8:05, 13:05, 18:05 and 22:30 plan the bids but do not send them. A planned bid is sent once, at a
moment drawn at random between 5 and 2 minutes before its offer ends. Until then it is only a row in the plan,
and every run may change or drop it without touching Kickbase.

Why (22 Dec 2026): of the first 5 decided bids, 3 won and 2 lost. Both lost bids had been placed before an evening
value update, the value then rose by more than the buffer (3.7 % and 2.8 % against 2.7 %), and another manager
got the player for exactly the new market value. The 3 winners had all been placed after the last update before
their offer ended. A bid placed minutes before the end is always priced on the final market value. It also tells
the other managers nothing; whether they could see it at all is not known (the offer count of the market, `ofc`,
has only ever shown our own bids: 435 market snapshots of 101 players, never more than one offer, always ours).

Random on the owner's wish: the other managers are believed to run engines too, and a fixed moment would always
put the same engine last.

What happens at that moment:
- Market and budget are read again. The number of offers before our bid is stored (`details.late.offers`); over
  time it shows whether bids of others are visible.
- Asking price unchanged since the plan: the planned bid is placed.
- Asking price changed (only possible between the value update and the end of the evening run): the bid is worked
  out again at the price of now. In the free phase it must still be worth an action (100k expected gain),
  otherwise it is not placed. A bid above the planned amount may go into debt up to the cap of the free phase
  (a third of the squad value), counting every other planned bid as won; close to a matchday it needs money
  that is there. Without that room the planned amount stays, which is then usually below the asking price.
- No bid (status `passed`) if the player is not fit, the offer is gone, a bid of ours is already there (placed by
  hand), the money is not there (in the free phase: the debt cap would be exceeded, since a sale that pays for
  the bid may come later; close to a matchday: the budget no longer fits the plan) or the squad is full (players plus our open offers).
- Only plans of the last 12 hours are used. One attempt per offer, no retry.

A sale that only makes room for a bid goes out at a moment drawn at random between 10 and 5 minutes before the
end of that offer, so always before the bid. The player is sold only if, as things stand at that moment, the bid
would be placed (same check as above, with the proceeds counted as money) and the squad really has no room for
it. Places that other planned bids will take (a free one, or one a sale has just made) do not count as room, so
offers that end almost together do not take each other's place. Otherwise nobody is sold (status `skipped`): the player we wanted is not fit, the squad has room after all,
the value of our player dropped by more than 5 % since the plan, or the lock is less than 4 days away by then.

Planning and claiming a planned row exclude each other by a Postgres advisory lock, also between the worker and a
run started by hand.

The price: no second chance. If the worker or Kickbase is down in those minutes, there is no bid. Not done:
reacting to how many others bid, and bidding in the last seconds.

## Open bids

A bid of the engine is open only for the last minutes of its offer (bids placed before the change above, or by
hand, run longer). Every run decides again about the engine's own open bids. A bid is **withdrawn** if the player
is now forecast to fall or is not fit, or if something clearly better needs the money (the open bid gets a bonus
of 100,000 so that equal offers do not make it swap back and forth). Order: withdraw, confirm it is gone, then
sell. A withdrawn bid is not placed again the same day. Bids changed or placed by hand in the app are never
touched; the money in any open offer of ours (as the market shows it) counts as tied up.

Limit: the engine only plans at 8:05, 13:05, 18:05 and 22:30; a player whose offer starts and ends between two
runs is missed. Players that are new on the market get their history and a forecast in the next of these runs
(at most 15 players per run, three requests each), not only in the evening.

A "buy only from the second day of a trend" rule was backtested and not adopted: only 1.5 % of the buy signals come
on day one, and those were on average the most profitable.

## Swapping for points (`kb/trading/upgrades.py`)
In the last 4 days before a lock the engine also swaps a player for a clearly better one:
- It bids only if the best eleven gains at least 20 expected points (our own threshold) and exactly
  one player drops out of it. At most 2 such bids are open at a time.
- The replaced player is sold only once the new one is in the squad, is not needed in the best
  eleven and the team stays complete. If the bid loses, nothing is sold.
- The bid may push the budget below zero if 95% of the replaced player's value covers the gap and
  the offer ends at least 24 hours before the lock, so that two runs remain for the sale. A sale
  covers one bid only. If the sale cannot happen (the old player is needed after all), the strict
  phase of the planner brings the budget back above zero.
- While such a bid is open the planner does not sell the promised player and sees only the
  uncovered part of the bid as tied up.
- A full squad has no place for the new player (until 1 Jan 2027 no such bid was made then). Now a
  bench player makes room: one that is in the best eleven neither before nor after the swap and is
  not needed for a complete team; of those the one expected to gain the least. It is sold 10 to 5
  minutes before the end of the offer, under the conditions described in "Bids are placed late",
  and its proceeds count as money for the bid. If the bid loses, the eleven is as it was. Players,
  open upgrade bids and the planner's bids all count towards a full squad.

## Assumptions that are not confirmed

- A negative budget at kickoff means no points (only a newspaper source, no official page found).
- There is no official maximum overdraft; 33 % of the squad value is our own cap.
- 10,000 money per expected point; 80 % chance that a bid with our buffer wins.

## Terms of service

The Kickbase terms forbid software that plays the game in place of the player and name account blocking as a
consequence (English terms, "Abuse & Malware" / "User content"; read 19 Dec 2026). The owner decided to use
automatic trading for their own account knowing this. The switch in the UI states the risk and has to be
accepted by each user for their own account. Nothing in this project tries to hide automated use.

## Live trading (`kb/trading/executor.py`)

A real trade is only sent if all of these are true: `DRY_RUN=false`, trading not paused, the user's switch on and
the risk accepted, usable credentials, and the kind of action (buy/sell) verified once by a real test.

- Each action is claimed in `trade_action` before it is sent and is sent at most once. POSTs are never retried.
- Market, squad and budget are read again right before. Sales and withdrawals are sent in the planning run, bids
  and the sales that make room for them shortly before the offer ends (see "Bids are placed late").
- A timeout or server error leaves the row `unknown` and switches the user off until they look.
- A run with more than 10 planned sales and withdrawals sends nothing (protection against a broken plan).
- Sales and withdrawals are only sent if planned in the last 15 minutes, bids if planned in the last 12 hours.

### Verifying (once, with the owner's account)

Request bodies come from the community spec. **Bid and withdraw were tested on 19 Dec 2026, selling to Kickbase on 20 Dec; all work** (the sale answers `{}` and the
player leaves the squad): the bid answers
`{"ofi": <offer id>}`, and the market entry then shows the own offer (`uop`, `uoid`, `ofs`). Do one test per kind, and check in the app:

    kb run test-bid <playerId> <price> --yes      # then withdraw it: kb run test-withdraw <playerId> <offerId> --yes
    kb run test-sell <playerId> --yes             # cannot be undone
    kb verify buy     /    kb verify sell         # only after the test did what it should
