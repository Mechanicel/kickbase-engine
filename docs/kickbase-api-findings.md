# Findings about the unofficial Kickbase API v4 (for the community docs)

What was observed against the real API (Dec 2026, women's Bundesliga league) compared with the
community spec `kevinskyba/kickbase-api-doc`. "Spec" is based on a read of `openapi_spec.yaml`; parts of it
(characters 79,808-139,904 and 259,616-end) were not read, so statements about those parts are marked.

| # | Observation (real API) | Status in the spec |
|---|---|---|
| 1 | `POST /v4/user/login` answers `tkn` (token), `tknex` (ISO time, valid 7 days), `chttkn`, `chtknex`, `u` (object with `id`, `name`, `email`, ...), plus `emve`, `srvl`, `isnu`, `isnr`, `emv`, `emvr`. | Earlier read: spec shows `token` and `user`, README says `tkn`. Login block not read this time: **verify**. |
| 2 | `GET .../players/{p}/marketValue/{92 or 365}`: both work. `it[].dt` = days since 1970-01-01, `it[].mv` is a float. Players that have not joined yet have `mv` 0 for the days before (sometimes 200+ days). | Timeframes and fields documented; epoch of `dt`, float type and the zero values are not. |
| 3 | `GET .../activitiesFeed?start=<offset>`: 25 entries per page, newest first, reaches back to the league start. Types: 3 = player put on the market (`data.pi`, `data.mv`), 15 = transfer (`data.t` 1 = purchase with buyer `byr`, 2 = sale with seller `slr`; `trp` price, `pi`, `pn`, `tid`), 22 (`bn`, `day`), 17, 26, 5. | Endpoint and `start` documented ("API-dependent"); page size, order, types and `data` fields are not. |
| 4 | `GET .../players/{p}/transfers` is **not** a history: it returns the current market info (`n`, `oui`, `iposl`, `iotm`, `mv`, `prc`, `ipl`, `ofs` = list of offers, `mi`). | Fields documented except `mi`. The history is `players/{p}/transferHistory` (not tested by us). |
| 5 | `GET .../managers/{m}/transfer`: `it[]` with `pi`, `pn`, `tid`, `tty`, `trp`, `dt`, `pim`. `tty` 1 = purchase, 2 = sale (matches the feed). | Fields incl. `tty` not documented. |
| 6 | Player status `st`: values 0, 1 and 2 seen in real data. | Spec lists 0 (available), 4 (injured), 128 (unknown) only. |
| 7 | Squad items (`managers/{m}/squad`) contain `lo` = slot in the manager's lineup (0 = goalkeeper, then defenders, midfielders, forwards); the field is absent if the player is not in the lineup. `lst` is not an "in lineup" flag. | `lo` documented only as "Lineup order/slot index" (lineup/overview); the squad response has no field table. |
| 8 | `lineup/overview`: `t` is the formation (seen: 5-4-1, 4-4-2, 3-5-2); `b` is a large negative number (about -94 million) that is not a budget. Lineups with 9 or 10 players exist (small squads). | `b` described as "Budget/balance indicator". Allowed formations are not documented anywhere; examples show 4-4-2, 4-3-3 and 4-2-4. |
| 9 | Position codes `pos`: 1 = GK, 2 = DEF, 3 = MID, 4 = FWD. Confirmed. | Documented correctly. |
| 10 | Match performance entries (`ph`): points `p` are missing for games not played; points can be negative. | Not documented as far as read. |
| 11 | `market` response: `mvud` is the time of the next daily market value update (UTC); values change around 22:00 Berlin time. | Not checked. |

Nothing in this file contains account data. Open points for a pull request: items 1, 3, 5, 6, 7 and 8 are
the most useful additions.
