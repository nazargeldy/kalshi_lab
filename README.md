# kalshi_lab

Order-flow monitoring, paper trading, and honest backtesting for **Kalshi**
prediction markets. Live on an Oracle VM as the `kalshi-lab` systemd service,
alerts via Telegram.

**[The paper account, live](https://nazargeldy.github.io/kalshi-paper-trader/)**: every bet,
redrawn every 30 minutes. Paper money only.

## Status (2026-12-30): paper money only where a year of replays made money

**Why the account lost half its money.** The alerts are coin flips after costs: they won
55.7% and needed 57.6%. About 85% of the loss is bet size (5% of the account a bet from
Nov 17 to Dec 24, now 1%), and December was unlucky on top (won 48%, needed 56%).

**What changed, from this date on. Nothing in the past was touched.**

- **Alerts are watched, not bet on.** They are still sent and still measured. The best kind
  found (a big order and the alert on the same side, 4-30 days to go) looked like +12% a bet
  at the prices of printed trades. At the price really asked a minute later it is +2%, 95% CI
  [-13%, +16%].
- **No more alerts against the very order that set them off.** The side came from the net flow
  of the last orders, so a big YES buyer could trigger a NO alert. Over a year those lost 5.2%
  a bet (n=1,703, CI [-10%, -0%]); on the live account 31 of them lost $481.
- **A better rule for the earnings calls** (`src/calls.py`): only while the best bid is at
  least 15c below the best offer, and up to half of a word's money at 61-90c.

| replay on real minute quotes, $5 a word | calls | new rule | first rule |
|---|---|---|---|
| Nov 2025 - Jul 2026 | 217 | +42% [+31%, +54%] | +25% [+17%, +32%] |
| Aug - Nov 25, 2026 | 174 | +19% [+4%, +34%] | +8% [-4%, +20%] |
| Nov 26 - Dec 24, looked at once, last | 27 | +2% [-31%, +35%] | +6% [-22%, +31%] |

  Over the year that is $804 on $2,482 used. The last month was flat for both rules. The
  61-90c part was chosen after a look at Aug-Nov, so expect the lower half of these ranges.
- **Five companies were blocked by their own ticker letters**: Netflix (NFLX holds "NFL"),
  Bank of America, Boeing, Hilton and Coinbase calls never reached the bot. Fixed, with 47
  other business markets.
- **Real dates.** Kalshi gives many company markets a far closing date (Feb 1 for a figure
  due Jan 5), so the 30-day limit dropped them. The expected date is used now: foot traffic,
  app downloads, card spending and home prices are back.
- **A watch on Palo Alto Networks** (`src/watch.py`), asked for by the owner: a Telegram message
  marked with two orange squares for every new market on the company, every bet and every result.
  Information only, outside the score, the daily cap and the paper account. It goes by
  the company's own series and by its name in the question; the first version (Oct 22 - Nov 18)
  looked for the letters PANW in the ticker, and 23 of its 74 messages were about a tennis match
  ("...PANWEI"). Replayed on
  all 2,180 orders since August: every one told, in 222 messages on 41 days, at most 24 a day.
- **The page tells the truth**: open bets at today's prices, closed markets never at $0, and
  the curve in the order Kalshi paid (real peak $1,179.51, not $1,345.65). The status line
  says when and why the account is not betting.

**The "insider" bets before the US strike on Cuba (Dec 28), and whether to copy such bets.**
Kalshi had no market on a US strike, so this bot could not have seen them. They were on
Polymarket's offshore site, where every account's trades are public: 59 accounts up to a week
old paid about $16,000 for YES at around 10-15c and made about $111,000. In the same days
another new account put $18,000 on "US invades Cuba", now worth about a sixth of that.

To see the bets nobody writes about, every purchase of $1,000+ within a day on a long shot (35c
or less) was read from the news markets that closed between Dec 2025 and Dec 2026 (1,607 had
one), with each account's opening date:

| accounts up to 7 days old | bets | won | price paid |
|---|---|---|---|
| all | 2,839 | 16.3% | 16.4c |
| war and world politics | 1,749 | 21.9% | 18.3c |
| AI and tech | 233 | 16.3% | 18.9c |
| business and economy | 569 | 2.8% | 9.0c |

New accounts are no better informed than the price. Copying the first such bet of each event,
2c worse, lost 26% per dollar (294 events, 95% CI [-45%, -5%]); two fresh accounts on the same
side within six hours lost 60% (37 events). The war row is one day: the strikes on Iran of
Feb 28. At 20c or less, 180 bets paid 5x or more and 1,586 lost everything. So no alert was
built from it. (Trades: Polymarket's public data API, read-only, no account.)

**A trap worth remembering: never filter on a market's final volume.** It is only known after
the end, and quiet markets that end with a big volume are the ones where something happened. A
commodity rule showed +30% a bet with the filter and nothing without it.

**Also tested in the last days of December, and dropped:**

- *Selling to impatient buyers outside earnings calls.* Once 1,000 contracts have traded and the
  planned close is at most 7 days away, offer YES 1c under the best offer, but only when that is
  at least 20c above what the last market seller got within the hour. $5 a market: +31% before
  August, +24% [0%, +53%] from August to Nov 25, then $1 made on $481 in the month looked at
  once, and -19% there if one rival always stands 1c in front of us. Worth another look on
  January's data, not worth paper money yet.
- *NO on "will it happen by" markets* two weeks to two months before the deadline, AI releases
  included: +13% to July, -1% since August.
- *Weekly AI-usage numbers read from public files:* the market knows them first (-5.0c a
  contract, n=1,470). *Forecasting weekly ship transits and airport counts:* the market
  forecasts better (-3c to +2c since August).
- *Commodity price ladders*, *offers left far away from the price*, and for earnings calls:
  offers before the call, after it, in its first 20 minutes, or with $10 a word.

## Status (2026-12-25): a second strategy, on paper, during earnings calls

The alerts only break even (next section), so the account needed something better.
`src/calls.py` is the first idea here that made money in every period it was tested on.

**Why it works.** While an earnings call is on, people buy YES on words that have not
been said yet, in a hurry, at whatever is asked. Buying YES at the asking price at
30-60c during a call won 17% of the time and needed 45% (n=1,683). Somebody is on the
other side of those trades. Buying NO at the asking price is not the way in: the spread
is 29c wide, and it made -1% a bet over the year (n=661) and -35% since September.
Leaving up an offer and waiting is.

**The rule**, fixed before the unseen month was opened: from minute 20 to minute 75 after
the call visibly starts (two words jump to 97c+ within 20 minutes), on words offered at
30-60c, offer to sell YES 1c below the best offer, about $5 a word, re-priced every 30
seconds, held to settlement. A fill counts only if a later YES buyer paid at least 1c more
than our offer.

The live module, replayed on Kalshi's real minute-by-minute quotes, every word of every call:

| period | calls with bets | used | made | per dollar | 95% CI |
|---|---|---|---|---|---|
| Nov 2025 - Jun 2026 | 142 | $1,567 | +$397 | +25% | [+17%, +34%] |
| Jul - Aug 2026 | 69 | $696 | +$83 | +12% | [-3%, +27%] |
| Sep - Nov 2026 | 78 | $583 | +$61 | +10% | [-5%, +26%] |
| Nov 26 - Dec 24, unseen | 19 | $118 | +$7 | +6% | [-20%, +30%] |
| all | 308 | $2,964 | +$548 | +18% | [+12%, +25%] |

**What to expect.** It is shrinking, it mostly runs in earnings season, and it does not
scale: since September, $10 a word made less in total than $5, and $15 made nothing. At
the recent pace that is about $60 a quarter on a $504 account. What a replay cannot show
is how other sellers react to our offers. The next calls are the real test: three small
ones from Jan 5, then the season from Jan 13, 59 listed through January 31.

**In the account.** Same account, same brakes (1% a word, 5% a call, half the account at
most, one stop for everything), measured on its own line on the dashboard. Nothing before
2026-12-25 changed. Trump markets are now also blocked by title, not only by ticker.

**Also tested on Dec 25, and dropped:** gas and diesel fair value from futures; metals
ladders priced from futures (+3.8c in the year, -1 to -22c in the unseen month); Polymarket
prices as a second opinion; how often a company said a word on past calls (the price already
knows); AI leaderboard updates (the market moves first); a minimum order size for alerts;
filtering calls by the height of the YES bid; and AI judgment on earnings words. For that
one, an AI forecast 450 words of the unseen month from the company and the word alone, before
seeing any price or result: log-loss 0.62 against the market's 0.49 a day before the call,
and mixing the two did not beat the market. Other live events (speeches, sports, TV) are no
way to grow this either: Kalshi went from 168 such events in October to 6 in December.

## Status (2026-12-24): the monitor was seeing 3% of the market

**The bug.** Every poll asked Kalshi for "the latest 200 trades". The market
prints 10,000-14,000 trades a minute, so that was about 1.4 seconds out of every
30. Replaying 9,000 markets both ways, the full feed raised a NO signal in 1,063,
the keyhole feed in 55, and only 13 of those matched a real signal. Live alerts up
to this date were mostly noise, and the strategy that was backtested is not the
one that ran.

**The fix** (`src/feed.py`): read every trade since the last poll, load each
market's real history before scoring it, and count one order as one trade. An
order that eats through the book prints as many trades with one timestamp (36% of
all trades), in no fixed order, and the score depended on that order. Replaying
four recorded weeks through the live loop now gives the backtest's alerts exactly
(87 of 87, same prices).

**Does the real signal make money? No, it breaks even.** NO alerts, score 65+, at
the next price somebody really paid, after fees:

| period | bets | per bet | 95% CI |
|---|---|---|---|
| Dec 2025 - May 2026 | 438 | -2.2% | [-12%, +7%] |
| Jun - Nov 2026 | 1,075 | +1.3% | [-7%, +10%] |
| whole year | 1,513 | +0.3% | [-6%, +7%] |
| Nov 26 - Dec 24, unseen (economics, politics, science/tech only) | 86 | -8.4% | [-32%, +14%] |

Also tried, and not reliable on later data: betting only on some market types,
resting orders on the alerts instead of buying, buying NO at 80-97c, earnings-call
word base rates, a model trained on 450,000 moments, and arbitrage inside events.

**Paper account.** Raising the stake to 5% on Nov 17 was sized for an edge that was
luck, and cost about half of the loss: the same alerts at the old size end at $773,
not $515. From 2026-12-24 (`RISK_TS` in `src/paper_trader.py`): 1% per bet, at most
half the account in open bets, at most 5% on bets that move together, and a stop
once these bets are down 15%. Entries are booked at the asking price. The dashboard
now leads with the win rate next to the win rate needed to break even; no stake
goes up until the first stays above the second over a few hundred settled bets.

## Earlier status (2026-09-13): the signal was measured and it carries no information

This project set out to find an edge in "unusual trade activity" on Kalshi —
size shocks, frequency bursts, one-sided taker flow, price momentum. It built a
live monitor, a $1,000 paper account, and a validation suite, then ran the
signal for three weeks and measured it against 609,646 real trades.

**Result: the signal is a coin flip at every horizon.**

| after alert | price went up | price went down | median move |
|---|---|---|---|
| +30 sec | 44% | 44% | 0¢ |
| +5 min | 48% | 47% | 0¢ |
| +30 min | 49% | 50% | 0¢ |
| +4 hours | 42% | 52% | −2¢ |
| settlement | 45% win | 55% lose | −2¢ |

Every way of trading it was tested with time-split validation (tune on the
first half of alerts, evaluate blind on the second). All fail:

| approach | blind out-of-sample ROI | verdict |
|---|---|---|
| Taker at alert price (what ran live) | −13.0% | ✗ |
| Category / score / side filters | in-sample gains vanish out-of-sample | ✗ |
| Maker: rest a bid, earn the spread (`maker_backtest.py`) | −17.4% [−36%, +3%] | ✗ |
| Momentum confirmation: wait 5 min, enter if held (`event_study.py`) | −17.4% [−37%, +3%] | ✗ |

The maker result is the instructive one. Bids were hit 80% of the time; when
hit, the trade won 40%; when not hit, 69%. The market fills you precisely when
you are wrong. Spread capture cannot rescue a quote placed on a coin flip.

**Live paper account:** 352 settled alerts, 45.7% win rate, −7.4% per-trade ROI
(CI [−19.1%, +4.8%]), account −48.8% after the flat-sizing fix (−63% before).
The account was not blown up by one bad bet; it was ground down by a small
negative edge multiplied by high turnover.

### Things that were real (and fixed)

- **Score was anti-predictive** (Spearman ρ = −0.10): the confidence score put
  the *most* money on the *worst* bets. Sizing is now flat. That alone recovered
  14 points of return on the same trades.
- **One-sided taker flow** was the only statistically significant signal — and
  it was negative (−49.7% ROI, CI upper −14%). Disabled 2026-08-28.
- **Range-ladder markets** (`KXBTC` "price range") went 23% / −52.6% ROI. Blocked.
- **Entertainment and Mentions** categories were significant losers. Blocked.
- **US politics is deliberately NOT blocked.** The old Polymarket rule banned it;
  Kalshi's trader base is US persons on a CFTC venue and the (tiny) sample was
  positive. There is no evidence for a ban here.

### Policy v2 (2026-09-17): account frozen, filtered signal under validation

A second look at the full 368-trade record (reconstructed from the dashboard
history) put numbers on where the money went, and the paper trader now
enforces the answers. All rules live in `src/rules.py` and are shared by the
monitor and the paper trader.

| finding | rule |
|---|---|
| Crypto price markets were 52% of trades, 41.7% win, −$535 | blocked (`KXBTC*`, `KXETH*`, ... and title match) |
| Entries under 20¢ went 1 for 23 (4.3% win vs 16% implied), −$369 | entry must be 25–88¢ (was 12–88) |
| 198 trades in 38 markets; 29 markets traded on both sides | one position per event, never the opposite side, no re-entry within 24h, checked against the DB so a restart cannot forget a position |
| $169 of a $385 account locked in bets settling Dec 2026 / Jan 2027 | market must settle within 14 days; `close_ts` is now stored per alert |
| Actual win rate 45.4% vs 47.7% market-implied: no edge to size | **no new positions** until 200 settled eligible alerts beat the implied rate by 4 points (the fee hurdle) |
| Time-to-close added up to +18 to the score, so daily crypto/weather got a head start and a YES alert on anything closing >3 days out was impossible (ceiling 69 < 75) | time-to-close is context only; threshold 75 → 60 so every category faces the same bar |

Alerts before the cutoff replay under the old rules so the historical curve is
not rewritten. Everything after it is still logged and settled; the dashboard's
"Signal Validation" panel shows the running actual-vs-implied test and the gate
opens automatically when it passes.

### What would be different next

Everything above asked *who is trading*. The untested direction is *what is the
true probability*, from a source retail traders do not price precisely — e.g.
weather markets vs. NWS forecast probabilities. Same validation bar applies.

## Layout

```
src/monitor_kalshi.py     live monitor: scores, filters, alerts, writes SQLite
src/feed.py               every trade since the last poll, merged into orders, with market history
src/calls.py              earnings-call desk: waiting offers during live calls (paper only)
src/watch.py              everything that happens to Palo Alto Networks markets, as information
src/paper_trader.py       $1,000 paper account replayed from the alert table; renders docs/index.html
src/rules.py              policy v2 entry rules + validation gate, shared by monitor and paper trader
src/notifier.py           Telegram delivery (bot token only, never a user account)
src/setup_telegram.py     one-shot: detects chat id after the user presses Start
src/resolve_alerts.py     settles alerts by exact ticker (Kalshi tickers are unique)
src/kalshi_client.py      RSA-PSS signed client. READ-ONLY - no order placement by design.

src/analyze_alerts.py     live results by side / score / entry / signal / series, bootstrap CIs
src/category_analysis.py  joins Kalshi's own event category onto alerts
src/fetch_tape.py         pulls the real post-alert trade tape for every settled alert
src/maker_backtest.py     maker-side simulation with a strict fill rule + blind validation
src/event_study.py        price path after alert; momentum-confirmation test
src/bt1y_fetch.py         one year of settled markets and their full trade tapes
src/bt1y_replay.py        replays that tape through the live scorer and rules
src/bt1y_report.py        tables from the replay (also bt1y_pockets.py, bt1y_uncapped.py)

src/fetch_history.py      historical market fetch (pre-live research)
src/fetch_by_series.py    series-driven fetch, skips KXMVE auto-generated junk
src/fetch_snapshots.py    pre-resolution price snapshots (lookahead-free)
src/calibration.py        SUPERSEDED - contaminated by lookahead on last_price
src/backtest.py           SUPERSEDED - dollar-weighted ROI flattered results
src/validate.py           equal-weighted ROI, Wilson + bootstrap CIs
src/sweep.py              parameter sweep harness

tests/                    checks of the live code: python tests/run.py
deploy/                   what the server runs besides src/ (see "On the server")
requirements.txt          the packages, in the versions the server has
docs/index.html           an early copy of the account page, August; the live one is linked on top
START_HERE.md             the prompt this project began with, August
accounts.json             paper account config (key IDs only, never key material)
data/                     gitignored: kalshi_alerts.db (alerts + 609k-trade tape), kalshi.db
```

## On the server

`/home/ubuntu/kalshi_lab` holds `src/`, `accounts.json`, `deploy/run_cycle.sh` (next to `src/`) and,
never in git, `.env` (`KALSHI_KEY_ID`, `KALSHI_PRIVATE_KEY_PATH`), the key and `data/`. The Telegram
token is in `~/.kalshi_keys/telegram.txt`.

- `deploy/kalshi-lab.service` keeps `src/monitor_kalshi.py` running.
- Cron starts `run_cycle.sh` every 30 minutes: settle what is decided, redraw the account page,
  push it to the `kalshi-paper-trader` repo.
- To try a change without sending anything: `python src/monitor_kalshi.py --dry-run --once`.

## Methodology rules (learned the hard way)

- **Equal-weighted ROI**, never dollar-weighted. Dollar-weighting flatters
  strategies with many tiny wins and occasional total losses.
- **Bootstrap CI on every number.** A result is only a result if the interval
  excludes zero.
- **Time-split validation.** Choose parameters on the first half by time, report
  the second half. An in-sample gain that disappears out-of-sample is noise —
  this happened to every filter tried.
- **No lookahead.** `last_price` on a settled market is a tautology. Use
  pre-resolution snapshots or the live tape.
- **Strict fill rule for maker sims.** A resting bid at P only counts as filled
  when a real trade printed *strictly below* P; same-price prints are ignored
  (queue position unknown).
- **Watch for parameter spikes.** A real effect is smooth across neighboring
  settings. One good cell surrounded by bad ones is noise.
- Fee model: taker `ceil(0.07·C·P·(1−P))`, maker `ceil(0.0175·C·P·(1−P))`
  (worst case; Kalshi's default maker multiplier is 0).

## Guardrails

- **No order placement.** The client cannot submit orders. Live trading would be
  a separate, deliberate, human-enabled step — and given the findings, is not
  recommended.
- **Secrets live outside the repo.** Private keys in `~/.kalshi_keys/`,
  Telegram token in `~/.kalshi_keys/telegram.txt`, `.env` gitignored. Key IDs
  (UUIDs) are safe to commit; key material never is.
- **Telegram bot tokens only.** Never a user account. Discord webhooks only,
  never a user token.
- **Sports** blocked (sharp, specialist-dominated). **15-minute / hourly
  direction markets** blocked (structurally unpredictable). **Crypto price
  markets** blocked entirely as of policy v2 (see above).

## Running

```bash
# live monitor (runs as systemd on the VM)
python src/monitor_kalshi.py              # add --dry-run --once to test

# rebuild the paper dashboard from the alert table
python src/paper_trader.py

# analysis
python src/analyze_alerts.py
python src/category_analysis.py --fetch   # first run fetches categories
python src/fetch_tape.py                  # pulls post-alert tape (once)
python src/maker_backtest.py
python src/event_study.py
```

## Operations

- VM service: `kalshi-lab` (the older `kalshi-monitor` unit is the retired
  Polymarket-era codebase — stopped and disabled, do not start it).
- SQLite is in WAL mode: most of the data can sit in the `-wal` file, so never
  copy only the `.db`. Back up with SQLite's backup API.
- Daily alert cap is 10; threshold 65 (raised from 60 on 2026-11-26). Expect about
  5 alerts a day. The threshold is deliberately *not* raised: the score is
  anti-predictive, so the lowest passing band is the best one.
