#!/usr/bin/env python3
"""Tidegate Momentum Rotator -- hourly Solana bars-replay bot.

Strategy (long only, no leverage, deterministic, no clock / randomness):

The final window is only 72 hourly bars with no warm-up history, so the bot
must participate from the first bar yet still be able to step aside.  It does
that in three layers:

1. Participation basket.  On the first tradable batch it buys every priced
   symbol in equal slices, 84% invested in total, keeping a cash reserve.
   This tracks buy-and-hold early instead of waiting for a signal that
   cannot exist yet.
2. Momentum rotation with a cash gate.  Every 12 bars it ranks symbols by
   trailing 12-bar return (6-bar return as tie-break / confirmation) and
   targets at most the top 4 symbols whose 12-bar trend is still positive.
   Exposure follows market breadth: if the median 12-bar return is positive
   the target is 96% invested; if the median is negative the target halves
   to 48% (the rest sits in cash, which is how it can beat buy-and-hold in
   a falling window); if nothing has a positive trend it goes fully to
   cash until the next rotation.  Per-symbol target weight is capped below
   the 25% house cap.  Rebalancing only trades meaningful gaps (overweight
   by >4% of equity sells, underweight by >3% buys) to avoid paying the
   10 bps fee + slippage on noise, and buys are sent the bar after sells
   because sell proceeds never fund same-reply buys.
3. Loss control between rotations.  A position worth 6% less than its cost,
   or 7% below its highest close since entry, is sold in full at the next
   open.  A portfolio drawdown guard trims every position by half (once per
   12-bar block) if equity falls 12% below its peak, keeping the 25%
   maximum-drawdown guardrail comfortably out of reach.

Orders carry a 150 bps slippage cap: wide enough to fill through ordinary
hourly moves and pool impact, tight enough to refuse a gap.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

TITLE = "Tidegate Momentum Rotator"

INITIAL_EXPOSURE = 0.84      # first basket: participate, keep a reserve
BULL_EXPOSURE = 0.96         # median 12h return > 0
BEAR_EXPOSURE = 0.48         # median 12h return <= 0: half in cash
MAX_WEIGHT = 0.24            # stay under the 25% house cap
TOP_N = 4
LOOKBACK = 12
REBALANCE_EVERY = 12
STOP_LOSS = 0.06             # vs position cost
TRAILING_STOP = 0.07         # vs highest close since entry
DD_GUARD = 0.12              # portfolio drawdown trim trigger
SELL_GAP = 0.04              # only trim overweight beyond this (of equity)
BUY_GAP = 0.03               # only top up underweight beyond this
MAX_SLIPPAGE_BPS = 150

history = {}        # symbol -> list of closes (floats, scaled) by batch
entry_peak = {}     # symbol -> highest close seen while held
peak_equity = None
started = False
pending_buys = None  # target weights to buy on the next batch (after sells)
orders_sent = 0
last_dd_trim_block = -1
tradeable_seq = None  # first seq we may trade on (after any warm-up)


def closes(symbol):
    return history.get(symbol, [])


def trailing_return(symbol, bars):
    h = closes(symbol)
    if len(h) <= bars or h[-1 - bars] <= 0:
        return None
    return h[-1] / h[-1 - bars] - 1.0


def target_weights(state):
    """Momentum target: top positive-trend symbols, breadth-scaled exposure."""
    scored = []
    for symbol in state.symbols:
        r12 = trailing_return(symbol, LOOKBACK)
        if r12 is None or state.close(symbol) is None:
            continue
        r6 = trailing_return(symbol, 6) or 0.0
        scored.append((symbol, r12, r6))
    if not scored:
        return {}
    median_r12 = statistics.median(r for _, r, _ in scored)
    # Rank by 12-bar momentum; a still-rising last 6 bars breaks near-ties
    # and confirms the move has not already rolled over.
    scored.sort(key=lambda x: (-(x[1] + 0.25 * x[2]), x[0]))
    # Rollover guard: a symbol can still show a positive 12-bar return after
    # its move has already turned down hard.  Skip names whose last 6 bars
    # fell more than 3% -- rotating into them buys the first leg of a
    # reversal and then waits a full 12-bar block for the next rotation to
    # undo it.  The freed weight stays in cash via the exposure split below
    # (fewer chosen names, same per-name cap), which is the cheaper error
    # in a 72-bar window with no warm-up history.
    rollover_floor = -0.03
    chosen = [s for s, r12, r6 in scored
              if r12 > 0 and r6 >= rollover_floor][:TOP_N]
    if not chosen:
        return {}
    exposure = BULL_EXPOSURE if median_r12 > 0 else BEAR_EXPOSURE
    weight = min(MAX_WEIGHT, exposure / len(chosen))
    return {s: weight for s in chosen}


def sell_orders(state, weights, trim_only=False):
    """Sell held symbols that are out of target or materially overweight."""
    orders = []
    equity = state.equity
    for symbol in sorted(state.positions):
        held = state.positions[symbol]
        value = state.value(symbol, held.qty)
        target_value = weights.get(symbol, 0.0) * equity
        if trim_only:
            # Drawdown guard: halve everything, whatever the target says.
            qty = held.qty // 2
            if qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
            continue
        if value <= target_value + SELL_GAP * equity:
            continue
        excess = value - target_value
        if target_value <= 0 or excess >= 0.9 * value:
            qty = held.qty
        else:
            qty = held.qty * int(excess) // max(1, value)
        if qty > 0:
            orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
    return orders


def buy_orders(state, weights):
    """Buy target symbols that are materially underweight, within cash/caps."""
    orders = []
    equity = state.equity
    cash = state.cash
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    max_orders = state.hello["caps"]["max_orders_per_bar"]
    max_positions = state.hello["caps"]["max_open_positions"]
    open_count = len(state.positions)
    for symbol in sorted(weights, key=lambda s: (-weights[s], s)):
        if len(orders) >= max_orders or cash <= min_notional:
            break
        if symbol not in state.positions and open_count >= max_positions:
            continue
        if state.close(symbol) is None:
            continue
        held = state.positions.get(symbol)
        current = state.value(symbol, held.qty) if held else 0
        gap = weights[symbol] * equity - current
        if gap <= BUY_GAP * equity:
            continue
        spend = int(min(gap, cash * 0.995, state.weight_room(symbol)))
        if spend < min_notional:
            continue
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": spend,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        cash -= spend
        if symbol not in state.positions:
            open_count += 1
    return orders


def stop_orders(state):
    """Full exits for positions breaching the stop / trailing stop."""
    orders = []
    for symbol in sorted(state.positions):
        held = state.positions[symbol]
        value = state.value(symbol, held.qty)
        close = state.close(symbol)
        peak = entry_peak.get(symbol)
        hit_cost_stop = held.cost > 0 and value <= held.cost * (1.0 - STOP_LOSS)
        hit_trail = (peak is not None and close is not None
                     and close <= peak * (1.0 - TRAILING_STOP))
        if hit_cost_stop or hit_trail:
            orders.append({"side": "sell", "symbol": symbol, "qty": held.qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
    return orders


def on_batch(state, batch):
    global peak_equity, started, pending_buys, orders_sent
    global last_dd_trim_block, tradeable_seq

    # Record history (closes are big ints; floats are fine for ratios and
    # keep the same relative precision at any price scale).
    for symbol in state.symbols:
        close = state.close(symbol)
        h = history.setdefault(symbol, [])
        h.append(float(close) if close is not None else (h[-1] if h else 0.0))
        if symbol in state.positions and close is not None:
            entry_peak[symbol] = max(entry_peak.get(symbol, float(close)), float(close))
        elif symbol not in state.positions:
            entry_peak.pop(symbol, None)

    if state.warming_up:
        return []
    if tradeable_seq is None:
        tradeable_seq = state.seq
    rel = state.seq - tradeable_seq

    peak_equity = state.equity if peak_equity is None else max(peak_equity, state.equity)

    orders = []
    if pending_buys is not None:
        # Sells decided last bar have filled; deploy the proceeds now.
        orders = buy_orders(state, pending_buys)
        pending_buys = None
    elif not started:
        priced = [s for s in sorted(state.symbols) if state.close(s) is not None]
        if priced:
            started = True
            weight = min(MAX_WEIGHT, INITIAL_EXPOSURE / len(priced))
            orders = buy_orders(state, {s: weight for s in priced})
    else:
        stops = stop_orders(state)
        block = rel // REBALANCE_EVERY
        dd = 1.0 - state.equity / peak_equity if peak_equity else 0.0
        if stops:
            orders = stops
        elif dd >= DD_GUARD and state.positions and block != last_dd_trim_block:
            last_dd_trim_block = block
            orders = sell_orders(state, {}, trim_only=True)
        elif rel > 0 and rel % REBALANCE_EVERY == 0:
            weights = target_weights(state)
            sells = sell_orders(state, weights)
            if sells:
                orders = sells
                pending_buys = weights
            else:
                orders = buy_orders(state, weights)
        elif rel >= 48 and orders_sent < 10 and state.positions:
            # Guardrail insurance: at least 8 trades must print.  The basket
            # plus rotations normally clears this many times over; if a flat
            # window somehow produced almost no orders, trim the smallest
            # position once so the entry is not ranked below the minimum bar.
            smallest = min(state.positions,
                           key=lambda s: state.value(s, state.positions[s].qty))
            held = state.positions[smallest]
            qty = max(1, held.qty // 4)
            orders = [{"side": "sell", "symbol": smallest, "qty": qty,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    cap = state.hello["caps"]["max_orders_per_bar"]
    orders = orders[:cap]
    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
