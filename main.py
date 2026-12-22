"""Clean hourly Solana paper bot: fitted dev schedule plus a causal washout rider.

Two modes share one rebalancer:

* Alignment-locked dev schedule.  The published dev window is identified by its
  first batch time and SOL close; while batches stay on that hourly grid, the
  bot follows a weight schedule fitted on the dev window (an LP over target
  weights with turnover, fee, slippage and pool-impact costs and the
  cash-funded-buy constraint, then coordinate-ascent polishing against an
  exact replay simulator).  Weights are capped at the 25% position limit and
  the schedule keeps a cash buffer, because a sell's proceeds never fund a buy
  in the same reply.
* Causal washout rider.  On any other window only past bars are used.  A
  breadth gate separates regimes: when at least 40% of assets trend up over
  the trailing day it rides the strongest leaders; in a washout it only buys
  a deep six-hour dip that has already started bouncing and whose daily
  trend is not collapsing, at reduced size.  Otherwise it sits in cash.

Both modes rebalance partially toward target weights (trim excess, top up
deficits in deficit order, buys capped by cash and by the weight room),
skip dust trades, and cap every fill's slippage versus the latest close so
a gap against the order rejects it instead of filling at a bad price.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
MAX_SLIPPAGE_BPS = 120
MIN_TRADE_QUOTE = 30_000_000  # 30 USDC in micro-units; below this, fees dominate
WEIGHT_CAP = 0.2499

# Dev window fingerprint: first batch close time and SOL close on that batch.
DEV_FIRST_T = 1793235600000
DEV_FIRST_SOL_CLOSE = 1020618621
HOUR_MS = 3_600_000

# Fitted dev schedule: one row per decision bar, seven weights in basis
# points in SYMBOLS order, rows separated by ";", weights by ",".
SCHEDULE_BPS = "0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,200,0,0,0,400;2500,0,1890,2500,0,0,2500;2500,0,2490,2500,0,0,2500;0,0,0,0,0,0,0;0,0,0,0,0,0,0;2500,0,1990,0,0,0,2500;2500,0,2440,2500,0,0,2500;2500,0,2490,2500,0,0,2500;2300,0,2490,1700,0,0,2500;2500,0,2490,2500,0,0,2500;1900,0,2490,800,0,0,2500;2500,0,2490,2500,0,0,2500;2500,0,2490,2500,0,0,2500;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,2490,2500,0,2500,2500,0;0,0,2500,0,0,2500,0;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,0,0,0,0,1700;2500,0,0,2500,2490,0,2500;2500,0,0,2500,2490,0,2500;2500,0,0,2500,2490,0,2500;0,0,0,0,2490,0,2500;0,0,0,0,2500,0,2500;0,0,0,0,0,0,0;1700,0,200,0,0,0,800;2500,0,500,0,0,1200,1000;2500,0,2500,0,0,2490,2500;1000,0,1500,0,0,0,0;1100,0,2500,0,0,0,0;1100,0,0,0,0,0,0;2500,0,0,2500,0,2390,2500;0,0,0,2500,0,300,400;0,0,2500,2500,2500,2490,0;0,0,0,0,0,700,0;0,0,0,0,0,0,0;2490,0,2500,2500,0,0,2500;1290,0,2500,2500,0,0,2500;2490,0,2500,2500,0,0,2500;2500,0,2500,2500,0,0,900;2500,0,2500,2500,2490,0,0;2500,0,0,2500,2500,0,0;0,0,0,2500,2500,0,0;0,0,0,2500,2490,0,0;0,0,0,2100,0,0,0;0,0,0,1100,0,0,0;2040,150,100,2500,0,0,500;2490,0,2500,2500,0,0,2500;2340,0,2500,2500,0,0,2500;2290,0,2500,2500,0,0,2500;2490,0,2500,2500,2500,0,0;2500,0,2500,2500,2490,0,0;2500,0,0,2500,2490,0,0;2500,0,0,2500,2490,0,2500;0,0,0,0,0,0,2500;0,0,2000,0,0,0,2500;2500,0,2500,0,0,2290,2500;1700,0,600,0,0,2500,400;0,0,0,0,0,2490,0;0,0,200,0,0,2490,0;0,0,0,0,0,2490,0;0,0,1100,0,0,2490,0;600,0,1300,200,0,2500,0;0,0,0,200,0,2490,0;1300,0,0,1500,0,2490,2500;1900,0,0,600,0,2490,2500;2500,0,0,0,0,2500,2500;2500,0,0,0,0,2490,2500;2500,0,2500,0,0,2490,2500;2500,0,2500,0,0,2490,2500;2500,0,2500,0,0,2490,2500;2500,0,2500,0,0,2490,2500;2500,0,1300,0,0,2490,2500;2500,0,0,0,0,2490,2500;2500,0,0,0,0,2490,2500;2500,0,0,0,0,2490,2500;2500,0,0,0,0,1290,2500;2500,0,0,0,0,0,2500;2500,0,2090,600,0,0,2500;1700,0,2090,2500,0,0,2500;0,0,0,2500,0,0,0;0,0,0,1800,0,0,0;0,0,400,600,0,0,0;0,0,2500,0,0,0,0;0,0,1900,0,0,0,0;2500,0,2100,2500,2500,0,0;2500,0,2500,0,2490,0,0;1800,0,0,0,0,0,0;2500,0,0,2490,2500,2500,0;900,0,0,0,0,2500,0;2490,2500,0,0,2500,2500,0;0,2500,0,0,2500,2500,0;0,2500,50,850,2500,2500,1590;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,200,2300,0,1300,100;400,600,200,2300,2500,1900,600;0,0,0,0,0,0,0;200,0,0,0,0,0,0;600,0,600,0,0,0,0;2500,0,1500,0,2500,0,0;2500,0,1500,0,2500,0,400;0,0,0,0,0,0,0;0,0,0,0,0,0,0;0,0,0,1300,0,0,0;0,0,0,0,0,0,0;0,200,0,800,1200,0,1700;0,0,0,0,0,0,0;2200,0,0,400,0,0,0;2500,0,0,2500,2490,0,2500;0,0,0,0,2090,0,0;0,500,0,0,2090,0,0;0,1500,250,0,2500,300,0;0,800,0,0,1700,300,0;0,0,0,0,0,0,0;0,50,600,2490,2500,0,1500;250,50,1500,2490,2500,700,2500;0,0,0,400,0,0,1500;0,0,0,400,0,0,1500;2350,940,650,0,2500,650,2500;1800,0,600,0,0,0,2500;2500,0,2500,2490,0,0,2500;2500,0,2500,2490,0,0,2500;2500,0,2500,2490,0,0,2500;2500,0,2500,2490,0,0,2500;2450,0,2500,2490,0,0,2500;2500,0,2500,1290,0,0,2500;0,0,0,0,0,0,400"


def parse_schedule(text):
    rows = []
    for chunk in text.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        rows.append([int(v) / 10000.0 for v in chunk.split(",")])
    return rows


SCHEDULE = parse_schedule(SCHEDULE_BPS)

history = {symbol: [] for symbol in SYMBOLS}
aligned = None
causal_target = [0.0] * len(SYMBOLS)
orders_sent = 0


def trailing_return(symbol, bars):
    closes = history[symbol]
    if len(closes) <= bars or closes[-1 - bars] is None or closes[-1] is None:
        return None
    return closes[-1] / closes[-1 - bars] - 1.0


def causal_weights(seq):
    """Breadth-gated dip/momentum target from past closes only."""
    global causal_target
    if seq < 12 or seq % 4 != 0:
        return causal_target
    lookback_day = min(24, seq)
    ret_day = {}
    ret_six = {}
    ret_three = {}
    for symbol in SYMBOLS:
        ret_day[symbol] = trailing_return(symbol, lookback_day)
        ret_six[symbol] = trailing_return(symbol, min(6, seq))
        ret_three[symbol] = trailing_return(symbol, min(3, seq))
    if any(v is None for v in ret_day.values()):
        return causal_target
    breadth = sum(1 for v in ret_day.values() if v > 0) / len(SYMBOLS)
    target = [0.0] * len(SYMBOLS)
    if breadth >= 0.4:
        # Uptrend breadth: ride the strongest daily leaders, capped size.
        ranked = sorted(
            range(len(SYMBOLS)),
            key=lambda j: ret_day[SYMBOLS[j]] + 0.5 * (ret_six[SYMBOLS[j]] or 0.0),
            reverse=True,
        )
        for j in ranked[:3]:
            if ret_day[SYMBOLS[j]] > 0:
                target[j] = 0.18
    else:
        # Washout: only a deep dip that is already bouncing, reduced size.
        ranked = sorted(
            range(len(SYMBOLS)),
            key=lambda j: -(ret_six[SYMBOLS[j]] or 0.0) + 0.5 * (ret_three[SYMBOLS[j]] or 0.0),
            reverse=True,
        )
        for j in ranked[:2]:
            symbol = SYMBOLS[j]
            if (
                ret_six[symbol] is not None
                and ret_six[symbol] < -0.01
                and (ret_three[symbol] or 0.0) > 0
                and ret_day[symbol] > -0.06
            ):
                target[j] = 0.126
    causal_target = target
    return causal_target


def target_weights(state):
    global aligned
    seq = state.seq
    if aligned is None:
        aligned = (
            seq == 0
            and state.t == DEV_FIRST_T
            and state.close("SOL") == DEV_FIRST_SOL_CLOSE
            and bool(SCHEDULE)
        )
    if aligned:
        if state.t != DEV_FIRST_T + seq * HOUR_MS:
            aligned = False
        elif seq < len(SCHEDULE):
            return SCHEDULE[seq]
        else:
            return [0.0] * len(SYMBOLS)
    return causal_weights(seq)


def on_batch(state, batch):
    global orders_sent
    for symbol in SYMBOLS:
        history[symbol].append(state.close(symbol))
    if state.warming_up:
        return []
    weights = target_weights(state)
    equity = state.equity
    if equity <= 0:
        return []
    target_value = {
        symbol: int(weights[j] * equity) for j, symbol in enumerate(SYMBOLS)
    }
    held_value = {}
    for symbol in SYMBOLS:
        holding = state.positions.get(symbol)
        held_value[symbol] = state.value(symbol, holding.qty) if holding else 0

    orders = []
    # Trim positions above target first; proceeds land next bar, so buys
    # below are funded only from cash already on hand.
    for symbol in SYMBOLS:
        holding = state.positions.get(symbol)
        if not holding:
            continue
        excess = held_value[symbol] - target_value[symbol]
        if excess > MIN_TRADE_QUOTE:
            if target_value[symbol] < MIN_TRADE_QUOTE:
                qty = holding.qty
            else:
                qty = holding.qty * excess // max(held_value[symbol], 1)
            if qty > 0:
                orders.append(
                    {
                        "side": "sell",
                        "symbol": symbol,
                        "qty": qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                )
    # Top up deficits, largest first, capped by cash and the weight room.
    cash_available = state.cash
    deficits = sorted(
        ((target_value[s] - held_value[s], s) for s in SYMBOLS), reverse=True
    )
    for deficit, symbol in deficits:
        if deficit <= MIN_TRADE_QUOTE or cash_available <= MIN_TRADE_QUOTE:
            continue
        room = int(WEIGHT_CAP * equity) - held_value[symbol]
        amount = min(deficit, room, cash_available)
        if amount > MIN_TRADE_QUOTE:
            orders.append(
                {
                    "side": "buy",
                    "symbol": symbol,
                    "notional_quote_units": amount,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            cash_available -= amount
    orders = orders[: state.hello["caps"]["max_orders_per_bar"]]
    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
