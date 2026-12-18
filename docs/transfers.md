# Transfer history: what the league feed shows

Source: `GET /v4/leagues/{id}/activitiesFeed?start=<offset>` (25 entries per page, newest first). The feed
reaches back to the start of the league (about 6 weeks, ~840 entries). It is stored completely in
`league_event`; purchases and sales are parsed into `league_transfer`. Collected on every market run
and on the daily run (it stops at the first page without anything new). One-off backfill:
`kb run backfill-events`.

Entry types seen: 3 = player put on the market (most entries), 15 = transfer, 22/26/17/5 = other
(bonuses etc., kept raw). Transfer entries: `data.t == 1` is a purchase (buyer `byr`), `2` a sale (seller `slr`),
`trp` is the price.

## Findings (27 purchases, 37 sales, 5 managers, since 2 Nov)

Premium = price paid / market value in effect at that moment - 1 (20 purchases have a value history).

- **65 % of the purchases were paid exactly at the market value** (= the asking price). Mean premium
  1.4 %, 70th percentile 1.1 %, 80th 2.6 %, 90th 8.0 %, maximum 9.7 %. No premium above 10 %.
- Sales (only 3 with a value history) went exactly at the market value: selling to Kickbase is a
  fixed price, no auction.
- By manager the premiums differ a lot (one pays 0 % on 8 purchases, the owner's 4 purchases averaged 3.9 %).

## Limits (read before using the numbers)

- Only **winning** prices are visible. We do not see bids that lost, so we cannot say how likely a given
  bid is to win. "65 % at asking price" means nobody outbid in those cases, not that an asking-price bid always wins.
- Small sample (20 usable purchases). Treat as a first orientation, it will grow every day.
- The market value of a player is taken from our daily history; purchases of players we never tracked
  (7 of 27) cannot be used.

## Consequence for bid suggestions (phase 4)

Start from the asking price and add a small buffer. A buffer of about 3 % would have covered roughly 80 to
85 % of the winning prices seen so far. Higher buffers only for players that are likely to be
contested (large expected gain), and never above the expected gain or the budget. To be improved as
more transfers are collected.
