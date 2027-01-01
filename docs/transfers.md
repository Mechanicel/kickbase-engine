# Transfer history: what the league feed shows

Source: `GET /v4/leagues/{id}/activitiesFeed?start=<offset>` (25 entries per page, newest first). The feed
reaches back to the start of the league (about 6 weeks, ~840 entries). It is stored completely in
`league_event`; purchases and sales are parsed into `league_transfer`. Collected on every market run
and on the daily run (it stops at the first page without anything new). One-off backfill:
`kb run backfill-events`.

An entry is recognised by its time, its type and its data without the fields that change while the
entry stays the same: image file names (`pim`, `tim`, `uim`; Kickbase renames them) and `mv` of type 3
(always the market value of today). Until 1 Jan 2027 the key covered all fields, so such entries were
stored again whenever a field changed (2,301 rows for 1,126 entries, 106 transfer rows for 97
transfers), and every run read several feed pages because something always looked new. Migration 0012
gave the stored entries the new key and removed the later copies.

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

## Bid suggestions (implemented)

Each buy recommendation carries a suggested bid:

- **Bid = asking price + buffer**, rounded up to full thousands.
- **Buffer** = the 80th percentile of the premiums the other managers actually paid (from
  `league_transfer`), limited to 1 to 8 %. Until 20 purchases with a value history are known, a fixed 3 % is used.
  Purchases of users who let the engine trade do not count: their bids contain this very buffer, so it only
  confirmed itself. On 1 Jan 2027 it was 2.6 % with them (50 purchases) and 0 % without (34), so the minimum of
  1 % applies.
- The buffer never exceeds **half of the expected 3-day gain**, so the gain is not paid away.
- A bid never exceeds the **budget that is left** after the bids ranked before it. A player is
  skipped if nothing is left of the expected gain after paying the bid.
- The expected net gain shown is the value forecast after 3 days minus the bid.

Not modelled: the probability that the bid wins (lost bids are not visible), money coming in from
sales, and bids on players that other managers will probably want more.
