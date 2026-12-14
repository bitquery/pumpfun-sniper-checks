# Pump.fun sniper checks

Five data checks on every new Pump.fun coin, with a pass or fail inside a second of its launch. One Python file on the Bitquery API. It reads data only and places no orders.

```mermaid
flowchart LR
  S[Bitquery stream: new coins and curve buys] --> M[(In memory: buys by block)]
  M --> C{Five checks}
  Q[Bitquery query: creator's and symbol's last 8 hours] --> C
  C --> P[PASS or FAIL line per coin]
```

## Run

```bash
pip install -r requirements.txt
```

```bash
BITQUERY_TOKEN=your_token python sniper_checks.py --watch 5
```

The number is how many minutes to watch. Get a token at https://account.bitquery.io.

To check one coin by its mint, as long as it launched in the last 8 hours:

```bash
BITQUERY_TOKEN=your_token python sniper_checks.py <mint>
```

`--watch` opens two feeds, and each feed counts as one stream, so 5 minutes is 10 stream-minutes. In `--watch`, each coin checked is one API call. `<mint>` makes two. The free trial listed 17 stream-minutes and 1,000 API points on the [pricing page](https://bitquery.io/pricing) on 14 December 2026, and that page counts a real-time call as 5 points.

## Output

```
FAIL 4gbAnLGzZcDkHs5K1MDpXeg6F2XFNNZfUPT43bMYv9kj JEPA  mayhem=off creator_coins=0 other_buyers=2 dev=3.42% symbol_repeats=7  751 ms  failed 3,5
FAIL BRoUCGxakRzvF7oziaGyTftP7TPw5x5d2JDSbDKfpump ULTRA  mayhem=on creator_coins=16 other_buyers=0 dev=0.35% symbol_repeats=35  751 ms  failed 1,2,5
FAIL 8QmXHzgNPJSLSjij3R173XUhFJYc75ApznRwtpTspump DARK  mayhem=off creator_coins=0 other_buyers=1 dev=31.15% symbol_repeats=2  752 ms  failed 3,4,5
FAIL CJXNtB7R1vcLCw9uwgSNK2mzN5Whv98yqtpkYjRTpump INTACT  mayhem=off creator_coins=2 other_buyers=4 dev=12.49% symbol_repeats=0  751 ms  failed 3,4
PASS FKMW1jrDnuskNJRXdaFv9GAdQ5vpf2pyg8PKUjnzpump SLUG  mayhem=off creator_coins=0 other_buyers=0 dev=0.7% symbol_repeats=0  750 ms
done: 102 coins checked, 3 passed all five, 1.6 MB received
```

Each line is one coin: the verdict, the mint, the symbol, the five values, the time from the create event to the verdict, and the numbers of the checks that failed.

## The five checks

| # | Check | Fails when | Read from |
| --- | --- | --- | --- |
| 1 | Mayhem mode | the coin was created with `is_mayhem_mode` on | the create record |
| 2 | Serial creator | the creator launched 5 or more other coins in the 8 hours before | query |
| 3 | Other first-block buyers | any wallet other than the creator bought in the block the coin was created in | stream |
| 4 | Dev buy | the creator bought more than 5% of the supply in that block | stream |
| 5 | Repeat symbol | another coin used the same symbol in the 8 hours before | query |

`check(mint)` returns the same thing as a dictionary:

```python
from sniper_checks import check
result = check("<mint>")
result["pass"]      # True or False
result["failed"]    # e.g. ["3_no_other_first_buyers", "5_symbol_is_new"]
result["checks"]    # each check's pass flag and the value behind it
```

## How it works

- `--watch` sends one subscription with two feeds: Pump.fun `create` and `create_v2` instructions, and bonding-curve trades whose method starts with `buy`.
- Buys are kept in memory by block and mint. When a coin's create record arrives, the watcher waits 0.75 seconds, then reads the coin's first-block buys from memory.
- While it waits, one query counts the creator's earlier coins and the earlier coins with the same symbol. The query covers launches older than 25 blocks (about 10 seconds). The watcher's own record of create events covers the 25 blocks after that.
- `check(mint)` with no stream reads the first-block buys from a query instead. That is right only once the coin is about 5 seconds old, so it waits until then.

## Four things that break a naive version

1. **A query cannot see the first block yet.** Asked the moment the create record arrived, the query returned the wrong first-block buys for 39 of 40 coins. After 2 seconds it was wrong for 21 of 40, and after 5 seconds for none. The stream had every first-block buy within half a second for 83 of 83 coins.
2. **First-block buys can trail the create record.** Over 83 new coins, the last first-block buy arrived up to 0.34 seconds after the create record. With a half-second wait, 1 of 26 coins in an earlier run got its dev buy after the verdict. The watcher waits 0.75 seconds. In the final run, 1 coin of 102 still got a dev buy after that wait; raise `SETTLE_SECONDS` to trade speed for it.
3. **Symbols carry wildcards.** A symbol such as `34%` or `A_B` turns a case-insensitive match into a pattern. Those symbols are matched exactly.
4. **The counts trail the chain too.** Asked at launch, the count query missed launches from the seconds before for 2 of 103 coins. The watcher counts the last 25 blocks from its own stream. In the final run, both counts matched a later query for 102 of 102 coins.

## Limits

- The real-time API holds 8 hours of create records, so checks 2 and 5 look back 8 hours. A creator who launched 50 coins last week and none today passes check 2.
- `check(mint)` on a coin older than a few minutes still works, but its 8-hour lookback starts at the coin's launch and may reach past what the API holds.
- Only buys whose method starts with `buy` are counted. A buy routed through another method is not seen.
- The creator is the wallet that signed the create transaction.
- Checks 3 and 4 look at the create block only. A wallet that buys one block later is not counted.
- Right after it connects, the watcher's own record of launches is empty, so a coin checked in the first 10 seconds can miss a launch from just before the connection.
- State is in memory. If the connection drops, the watcher reconnects after two seconds, and coins created during the gap are not checked.
- Passing is not a buy signal. See the numbers below.
- The code reads data only. It places no orders and holds no keys.

## Measured

Pump.fun coins priced in SOL and created 5 to 11 December 2026 (UTC), each followed for 24 hours. Successful transactions only.

- 250,906 coins launched. 151,593 had Mayhem mode on (60.4%) and fail check 1. The other 99,313 are the standard coins below.
- Share of standard coins failing each check: serial creator 35.2%, other first-block buyers 38.4%, dev buy over 5% 38.9%, repeat symbol 65.5%.
- 13,721 coins passed all five: 5.5% of launches, about 1 in 18.

Price is the bonding-curve price, compared with the price at the end of the create block.

| Standard coins | Coins | Above entry after 1 min | Above entry after 24 h | Down over 10% after 1 min | Graduated within 24 h |
| --- | --- | --- | --- | --- | --- |
| Passed all checks | 13,721 | 43.8% | 7.9% | 0.0% | 0.15% |
| Failed 1 check | 29,515 | 24.4% | 3.4% | 9.3% | 1.07% |
| Failed 2 checks | 29,197 | 22.7% | 2.8% | 30.3% | 2.89% |
| Failed 3 checks | 18,629 | 23.0% | 0.8% | 65.5% | 4.42% |
| Failed 4 checks | 8,251 | 15.0% | 0.3% | 80.2% | 2.30% |
| All standard coins | 99,313 | 25.5% | 3.1% | 30.6% | 2.21% |

A coin that passes has a dev buy of 5% or less and no other first-block buyers, so its curve price has under 10% to fall: the 0.0% is built in. It was above its entry price a minute later more often (43.8% against 25.5%). It was also 15 times less likely to graduate than the average standard coin: 83% of the coins that graduated had a dev buy over 5%. Mayhem-mode coins have no price path here.

The write-up is on the [Bitquery blog](https://bitquery.io/blog/solana-sniper-bot-launch-detection-safety-checks).
