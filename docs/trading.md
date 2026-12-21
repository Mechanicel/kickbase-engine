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
| more than 4 days (a normal week: Fri-Mon; the whole winter break) | trades for gain. Fewer than 11 is fine. Debt up to a third of the squad value (our own cap), also without surplus players |
| 4 to 2 days (Tue, Wed) | filling the team comes first: bids on players for the missing positions, also without a gain, only offers that end before the lock; never sells below what can play now; budget >= 0 after all bids; bids only with money that is there |
| last 2 days | budget >= 0 beats everything (selling below 11 is allowed for that), then fill the team |

- "Can play" counts fit players by position (injured or suspended ones do not count; two goalkeepers are one player on the pitch). Budget assumes all bids win; a gap
  counts as filled only by offers that end before the lock.
- No guarantee: if the market has nobody suitable, money is short or a bid loses, a slot stays empty.
- Maximum squad size: 16 (confirmed by the owner).

## Open bids

Every run decides again about the engine's own open bids. A bid is **withdrawn** if the player is now forecast to
fall or is not fit, or if something clearly better needs the money (the open bid gets a bonus of 100,000 so that
equal offers do not make it swap back and forth). Order: withdraw, confirm it is gone, then sell, then bid. A
withdrawn bid is not placed again the same day. Bids changed or placed by hand in the app are never touched; the
money in any open offer of ours (as the market shows it) counts as tied up.

Limit: the engine only runs at 8:05, 13:05, 18:05 and 22:30; an offer that ends in between cannot be reacted to.
Players that are new on the market get their history and a forecast in the next of these runs (at most 15
players per run, three requests each), not only in the evening.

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
- Market, squad and budget are read again right before; sales run before bids.
- A timeout or server error leaves the row `unknown` and switches the user off until they look.
- A run with more than 10 planned actions sends nothing (protection against a broken plan).
- Only actions planned in the last 15 minutes are sent.

### Verifying (once, with the owner's account)

Request bodies come from the community spec. **Bid and withdraw were tested on 19 Dec 2026, selling to Kickbase on 20 Dec; all work** (the sale answers `{}` and the
player leaves the squad): the bid answers
`{"ofi": <offer id>}`, and the market entry then shows the own offer (`uop`, `uoid`, `ofs`). Do one test per kind, and check in the app:

    kb run test-bid <playerId> <price> --yes      # then withdraw it: kb run test-withdraw <playerId> <offerId> --yes
    kb run test-sell <playerId> --yes             # cannot be undone
    kb verify buy     /    kb verify sell         # only after the test did what it should
