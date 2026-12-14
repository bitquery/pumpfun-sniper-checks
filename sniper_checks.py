"""Five data checks on a new Pump.fun coin, answered from the Bitquery API in under a second.

  check(mint)  ->  {"pass": bool, "failed": [...], "checks": {...}, "ms": ...}

Run:  BITQUERY_TOKEN=... python sniper_checks.py <mint>           check one coin
      BITQUERY_TOKEN=... python sniper_checks.py --watch 5        check every new coin for 5 minutes

Data only. This code places no orders.
"""
import asyncio, json, os, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
HTTP_URL = "https://streaming.bitquery.io/graphql"
WS_URL = "wss://streaming.bitquery.io/graphql?token="
SUPPLY = 1_000_000_000      # tokens every Pump.fun coin starts with
LOOKBACK_HOURS = 8          # the real-time API holds 8 hours of create records
MAX_CREATOR_COINS = 4       # check 2 fails at 5 or more earlier coins in the lookback
MAX_DEV_SHARE = 0.05        # check 4 fails above 5% of supply
SETTLE_SECONDS = 0.75       # --watch waits this long for the create block's buys to arrive on the stream
QUERY_DELAY_SECONDS = 5     # a query sees a block's trades about this long after the block
RECENT_SLOTS = 25           # --watch counts launches from the last 25 blocks (10 s) from the stream, not the query

CREATE_FIELDS = """
      Block { Slot Time }
      Transaction { Signature Signer }
      Instruction {
        Program { AccountNames
          Arguments { Name Value {
            ... on Solana_ABI_String_Value_Arg { string }
            ... on Solana_ABI_Boolean_Value_Arg { bool } } } }
        Accounts { Address }
      }"""

CREATE_PROGRAM = 'Program: {Address: {is: "%s"}, Method: {in: ["create", "create_v2"]}' % PUMP

# The coin's create record, found by its mint.
CREATE_QUERY = """
query ($mint: String!) {
  Solana {
    Instructions(
      where: {Instruction: {%s}, Accounts: {includes: {Address: {is: $mint}}}},
        Transaction: {Result: {Success: true}}}
      limit: {count: 1}
    ) {%s
    }
  }
}""" % (CREATE_PROGRAM, CREATE_FIELDS)

# Checks 3 and 4: who bought in the block the coin was created in.
FIRST_BLOCK = """
    first_block: DEXTrades(
      where: {Trade: {Dex: {ProtocolName: {is: "pump"}}, Buy: {Currency: {MintAddress: {is: $mint}}}},
        Instruction: {Program: {Method: {startsWith: "buy"}}},
        Block: {Slot: {eq: $slot}},
        Transaction: {Result: {Success: true}}}
    ) {
      Transaction { Signer }
      Trade { Buy { Amount } }
    }"""

# Checks 2 and 5: earlier coins by the same creator, and earlier coins with the same symbol.
CHECKS_QUERY = """
query (%(mint_variable)s$creator: String!, $symbol: String!, $slot: String!, $since: DateTime!) {
  Solana {%(first_block)s
    creator_coins: Instructions(
      where: {Instruction: {%(program)s}},
        Transaction: {Result: {Success: true}, Signer: {is: $creator}},
        Block: {Time: {since: $since}, Slot: {lt: $slot}}}
    ) { count }
    same_symbol: Instructions(
      where: {Instruction: {%(program)s,
          Arguments: {includes: {Name: {is: "symbol"}, Value: {String: {%(match)s: $symbol}}}}}},
        Transaction: {Result: {Success: true}},
        Block: {Time: {since: $since}, Slot: {lt: $slot}}}
    ) { count }
  }
}"""

# --watch: one stream with every new coin and every Pump.fun buy.
SUBSCRIPTION = """
subscription {
  Solana {
    creates: Instructions(
      where: {Instruction: {%s}}, Transaction: {Result: {Success: true}}}
    ) {%s
    }
    buys: DEXTrades(
      where: {Trade: {Dex: {ProtocolName: {is: "pump"}}},
        Instruction: {Program: {Method: {startsWith: "buy"}}},
        Transaction: {Result: {Success: true}}}
    ) {
      Block { Slot }
      Transaction { Signer }
      Trade { Buy { Amount Currency { MintAddress } } }
    }
  }
}""" % (CREATE_PROGRAM, CREATE_FIELDS)


def token():
    if not os.environ.get("BITQUERY_TOKEN"):
        sys.exit("set BITQUERY_TOKEN to your Bitquery access token")
    return os.environ["BITQUERY_TOKEN"]


def gql(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode()
    request = urllib.request.Request(HTTP_URL, data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + token()})
    with urllib.request.urlopen(request, timeout=20) as response:
        out = json.loads(response.read())
    if out.get("errors"):
        raise RuntimeError(json.dumps(out["errors"])[:500])
    return out["data"]["Solana"]


def parse_create(row):
    """Turn a create record into the few fields the checks need."""
    program = row["Instruction"]["Program"]
    args = {a["Name"]: a["Value"] for a in program["Arguments"]}
    mint = row["Instruction"]["Accounts"][program["AccountNames"].index("mint")]["Address"]
    return {
        "mint": mint,
        "symbol": (args.get("symbol") or {}).get("string") or "",
        "creator": row["Transaction"]["Signer"],
        "slot": str(row["Block"]["Slot"]),
        "time": row["Block"]["Time"],
        "mayhem": bool((args.get("is_mayhem_mode") or {}).get("bool")),   # absent on the older create method
    }


def find_create(mint):
    rows = gql(CREATE_QUERY, {"mint": mint})["Instructions"]
    if not rows:
        raise LookupError("no create record for %s in the last 8 hours" % mint)
    return parse_create(rows[0])


def exact(symbol):
    """% and _ are wildcards in a case-insensitive match, so a symbol that contains them is matched exactly."""
    return any(ch in symbol for ch in "%_\\")


def fetch(coin, with_first_block, before_slot=None):
    """One request: the creator's and the symbol's earlier coins, and the first-block buys if asked for."""
    created = datetime.fromisoformat(coin["time"].replace("Z", "+00:00"))
    since = (created - timedelta(hours=LOOKBACK_HOURS)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    symbol = coin["symbol"].strip()
    variables = {"creator": coin["creator"], "symbol": symbol, "slot": before_slot or coin["slot"], "since": since}
    parts = {"program": CREATE_PROGRAM, "mint_variable": "", "first_block": "",
             "match": "is" if exact(symbol) else "likeCaseInsensitive"}
    if with_first_block:
        parts.update(mint_variable="$mint: String!, ", first_block=FIRST_BLOCK)
        variables["mint"] = coin["mint"]
    return gql(CHECKS_QUERY % parts, variables)


def check(mint, create=None):
    """Run the five checks on one coin, from queries alone. `create` skips the lookup by mint."""
    started = time.time()
    coin = create or find_create(mint)
    created = datetime.fromisoformat(coin["time"].replace("Z", "+00:00"))
    wait = QUERY_DELAY_SECONDS - (time.time() - created.timestamp())
    if wait > 0:                                  # a query cannot see the create block's trades yet
        time.sleep(wait)
    data = fetch(coin, with_first_block=True)
    first_block = [(t["Transaction"]["Signer"], float(t["Trade"]["Buy"]["Amount"])) for t in data["first_block"]]
    return verdict(coin, data, first_block, started)


def verdict(coin, data, first_block, started, recent=(0, 0)):
    """Turn the data into five pass or fail answers. first_block is [(signer, tokens), ...].
    recent is (creator's coins, same-symbol coins) seen on the stream and not yet in the query."""
    dev_tokens = sum(tokens for signer, tokens in first_block if signer == coin["creator"])
    others = {signer for signer, _ in first_block if signer != coin["creator"]}
    dev_share = dev_tokens / SUPPLY
    creator_coins = recent[0] + (int(data["creator_coins"][0]["count"]) if data["creator_coins"] else 0)
    same_symbol = recent[1] + (int(data["same_symbol"][0]["count"]) if data["same_symbol"] else 0)

    checks = {
        "1_mayhem_off":            {"pass": not coin["mayhem"],                 "value": "on" if coin["mayhem"] else "off"},
        "2_creator_not_serial":    {"pass": creator_coins <= MAX_CREATOR_COINS, "value": creator_coins},
        "3_no_other_first_buyers": {"pass": not others,                         "value": len(others)},
        "4_dev_buy_small":         {"pass": dev_share <= MAX_DEV_SHARE,         "value": round(100 * dev_share, 2)},
        "5_symbol_is_new":         {"pass": same_symbol == 0,                   "value": same_symbol},
    }
    failed = [name for name, result in checks.items() if not result["pass"]]
    return {"mint": coin["mint"], "symbol": coin["symbol"], "creator": coin["creator"], "slot": coin["slot"],
            "created": coin["time"], "pass": not failed, "failed": failed, "checks": checks,
            "ms": round((time.time() - started) * 1000)}


def line(result):
    c = result["checks"]
    symbol = "".join(ch for ch in result["symbol"] if ch.isprintable())   # symbols are typed by the creator
    return "%s %s %s  mayhem=%s creator_coins=%s other_buyers=%s dev=%s%% symbol_repeats=%s  %d ms%s" % (
        "PASS" if result["pass"] else "FAIL", result["mint"], symbol,
        c["1_mayhem_off"]["value"], c["2_creator_not_serial"]["value"], c["3_no_other_first_buyers"]["value"],
        c["4_dev_buy_small"]["value"], c["5_symbol_is_new"]["value"], result["ms"],
        "" if result["pass"] else "  failed " + ",".join(name[0] for name in result["failed"]))


def revise(key, buys, judged, stats):
    """A first-block buy reached the stream after the verdict: judge the coin again and say so."""
    create, data, recent, started, old = judged[key]
    new = verdict(create, data, list(buys[key]), started, recent)
    judged[key] = (create, data, recent, started, new)
    if any(new["checks"][name] != old["checks"][name] for name in ("3_no_other_first_buyers", "4_dev_buy_small")):
        stats["passed"] += new["pass"] - old["pass"]
        stats["revised"] += 1
        print("REVISED " + line(new), flush=True)


async def check_new_coin(create, buys, creates, judged, stats):
    started = time.time()
    slot = int(create["slot"])
    key = (create["slot"], create["mint"])
    # Checks 2 and 5: the query lags the chain by a few seconds, so it counts launches older than
    # RECENT_SLOTS blocks and the stream's own record of creates covers the blocks after that.
    counts = asyncio.create_task(asyncio.to_thread(fetch, create, False, str(slot - RECENT_SLOTS)))
    await asyncio.sleep(SETTLE_SECONDS)                                       # checks 3 and 4 need the block's buys
    first_block = list(buys.get(key, []))
    symbol = create["symbol"].strip()
    same = (lambda other: other == symbol) if exact(symbol) else (lambda other: other.lower() == symbol.lower())
    late = [c for c in creates if slot - RECENT_SLOTS <= int(c["slot"]) < slot]
    recent = (sum(c["creator"] == create["creator"] for c in late), sum(same(c["symbol"].strip()) for c in late))
    try:
        data = await counts
        result = verdict(create, data, first_block, started, recent)
    except Exception as err:                      # one failed request must not stop the watcher
        print("ERROR %s %s" % (create["mint"], str(err)[:200]), flush=True)
        return
    stats["checked"] += 1
    stats["passed"] += result["pass"]
    print(line(result), flush=True)
    judged[key] = (create, data, recent, started, result)   # kept so a late buy can revise the verdict
    if len(buys.get(key, ())) > len(first_block):            # a buy arrived while the query was answering
        revise(key, buys, judged, stats)


async def watch(minutes):
    import websockets
    stats, tasks, stop_at = {"checked": 0, "passed": 0, "revised": 0, "bytes": 0}, set(), time.time() + minutes * 60
    buys = {}                                     # (slot, mint) -> [(signer, tokens)]
    creates = []                                  # create records from the last minute
    judged = {}                                   # (slot, mint) -> the verdict already printed, and its inputs
    while time.time() < stop_at:
        try:
            async with websockets.connect(WS_URL + token(), subprotocols=["graphql-ws"], max_size=None) as ws:
                await ws.send(json.dumps({"type": "connection_init"}))
                await ws.send(json.dumps({"id": "1", "type": "start", "payload": {"query": SUBSCRIPTION}}))
                while time.time() < stop_at:
                    raw = await asyncio.wait_for(ws.recv(), timeout=30)
                    stats["bytes"] += len(raw)
                    msg = json.loads(raw)
                    if msg.get("type") in ("error", "connection_error"):
                        sys.exit("stream refused: " + json.dumps(msg)[:500])
                    data = ((msg.get("payload") or {}).get("data") or {}).get("Solana") or {}
                    late = set()
                    for buy in data.get("buys") or []:
                        key = (str(buy["Block"]["Slot"]), buy["Trade"]["Buy"]["Currency"]["MintAddress"])
                        buys.setdefault(key, []).append((buy["Transaction"]["Signer"], float(buy["Trade"]["Buy"]["Amount"])))
                        if key in judged:
                            late.add(key)
                    for key in late:              # first-block buys that came after the verdict
                        revise(key, buys, judged, stats)
                    for row in data.get("creates") or []:
                        create = parse_create(row)
                        creates.append(create)
                        task = asyncio.create_task(check_new_coin(create, buys, creates, judged, stats))
                        tasks.add(task)
                        task.add_done_callback(tasks.discard)
                        for held in (buys, judged):   # forget blocks about a minute old
                            for key in [k for k in held if int(k[0]) < int(create["slot"]) - 150]:
                                del held[key]
                        creates[:] = [c for c in creates if int(c["slot"]) >= int(create["slot"]) - 150]
        except websockets.InvalidStatus as err:   # the server refused the connection, usually a bad token
            sys.exit("stream refused (HTTP %s): check BITQUERY_TOKEN" % err.response.status_code)
        except (OSError, asyncio.TimeoutError, websockets.ConnectionClosed) as err:
            print("stream dropped (%s), reconnecting" % type(err).__name__, flush=True)
            await asyncio.sleep(2)
    if tasks:
        await asyncio.wait(tasks, timeout=30)
    print("done: %d coins checked, %d passed all five, %d revised after a late buy, %.1f MB received" % (
        stats["checked"], stats["passed"], stats["revised"], stats["bytes"] / 1e6))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--watch":
        asyncio.run(watch(float(sys.argv[2]) if len(sys.argv) > 2 else 5))
    elif len(sys.argv) > 1:
        result = check(sys.argv[1])
        print(line(result))
        print(json.dumps(result, indent=2))
    else:
        sys.exit(__doc__)
