"""Solana 1H paper sprint: diversified trend / momentum basket.

My own design for a short, unseen three-day hourly window:

* Start invested rather than waiting for a long indicator warm-up that a
  72-bar contest cannot afford.  With little history the first basket is
  tilted toward the deeper, steadier names; with warm-up history it is
  chosen by the same score used later.
* Score every symbol from 6h and 24h returns, fast/slow EMA separation,
  distance from the slow EMA, and a volatility penalty.
* Hold at most five scored names (plus a small hysteresis slot for a
  holding that has only just slipped down the ranking), each well under
  the 25% venue cap, and keep a cash buffer.
* Rebalance only every few bars and only outside a tolerance band, so
  the 10 bps fee plus modelled slippage/impact is not paid for noise.
* Between rebalances, act only on clear trend breaks, deep losses with
  a negative score, or a sharp give-back after a large gain.
* Cut gross exposure as portfolio drawdown from its peak grows.

Everything is a deterministic function of the bars and account state
sent by the harness: no clock, no environment, no randomness, and all
rankings have an explicit alphabetical tie-break.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

# Fixed universe order is only a prior for the very first basket and a
# deterministic tie-break; later ranks come from observed bars.
UNIVERSE = ("SOL", "WETH", "JITOSOL", "RAY", "WIF", "POPCAT", "FARTCOIN")
PRIOR_WEIGHT = {
    "SOL": 0.18,
    "WETH": 0.16,
    "JITOSOL": 0.14,
    "RAY": 0.12,
    "WIF": 0.10,
    "POPCAT": 0.08,
    "FARTCOIN": 0.08,
}
RANK_WEIGHT = (0.18, 0.17, 0.16, 0.14, 0.12, 0.08)
CASH_BUFFER = 0.10
REBALANCE_EVERY = 4
TOLERANCE = 0.035
MIN_TRADE_FRACTION = 0.015
BUY_SLIPPAGE_BPS = 110
SELL_SLIPPAGE_BPS = 160


class SymbolTrack:
    """Close history and EMAs for one symbol, updated once per bar."""

    __slots__ = ("closes", "ema_fast", "ema_slow", "last_seq")

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.last_seq = -1

    def update(self, seq, close):
        if seq == self.last_seq or close <= 0:
            return
        self.last_seq = seq
        price = float(close)
        self.closes.append(price)
        if len(self.closes) > 120:
            del self.closes[:-120]
        if self.ema_fast is None:
            self.ema_fast = price
            self.ema_slow = price
        else:
            # Roughly 6h and 20h EMAs: fast enough for a 3-day window,
            # slow enough that one noisy hour does not flip the book.
            self.ema_fast += (2.0 / 7.0) * (price - self.ema_fast)
            self.ema_slow += (2.0 / 21.0) * (price - self.ema_slow)

    def ret(self, bars_back):
        if len(self.closes) < 2:
            return 0.0
        ref = self.closes[-min(bars_back + 1, len(self.closes))]
        return self.closes[-1] / ref - 1.0 if ref > 0 else 0.0

    def volatility(self):
        tail = self.closes[-25:]
        if len(tail) < 4:
            return 0.01
        rets = [math.log(tail[i] / tail[i - 1]) for i in range(1, len(tail))]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return math.sqrt(var)


class Strategy:
    def __init__(self):
        self.tracks = {symbol: SymbolTrack() for symbol in UNIVERSE}
        self.peak_equity = 0
        self.orders_sent = 0
        self.cooldown_until = {}
        self.follow_up_at = None
        self.last_rebalance = -100

    # -- scoring -----------------------------------------------------
    def score(self, symbol):
        track = self.tracks[symbol]
        if len(track.closes) < 3 or track.ema_slow in (None, 0):
            # Steadier names get a tiny prior so the opening basket is
            # sensible before any return can be measured.
            return PRIOR_WEIGHT[symbol] * 0.05
        ret_fast = track.ret(6)
        ret_slow = track.ret(24)
        spread = track.ema_fast / track.ema_slow - 1.0
        distance = track.closes[-1] / track.ema_slow - 1.0
        vol = track.volatility()
        raw = (
            2.2 * ret_fast
            + 1.4 * ret_slow
            + 2.0 * spread
            + 0.8 * distance
            - 1.1 * vol
        )
        return max(-0.60, min(0.60, raw))

    def ranked(self, state):
        available = [s for s in UNIVERSE if state.close(s) is not None]
        return sorted(available, key=lambda s: (-self.score(s), s))

    def exposure_scale(self, state, ranking):
        """Gross-exposure dial from breadth and portfolio drawdown."""
        if not ranking:
            return 0.0
        positive = sum(1 for s in ranking if self.score(s) > 0.0)
        if positive >= 5:
            scale = 1.0
        elif positive >= 3:
            scale = 0.82
        elif positive >= 1:
            scale = 0.58
        else:
            # Broadly falling tape: keep only a toe in the water so a
            # V-shaped reversal is not missed entirely.
            scale = 0.30
        if self.peak_equity > 0:
            drawdown = 1.0 - state.equity / self.peak_equity
            if drawdown > 0.16:
                scale *= 0.35
            elif drawdown > 0.10:
                scale *= 0.60
            elif drawdown > 0.06:
                scale *= 0.82
        return scale

    def targets(self, state, tradable_index):
        ranking = self.ranked(state)
        scale = self.exposure_scale(state, ranking)
        # Late in a 72-bar window a fresh buy has little time to earn
        # back its round-trip costs; taper rather than slam shut.
        if tradable_index >= 66:
            scale *= 0.45
        elif tradable_index >= 60:
            scale *= 0.75
        chosen = []
        for symbol in ranking:
            if len(chosen) >= 5:
                break
            if self.cooldown_until.get(symbol, -1) > tradable_index:
                continue
            if self.score(symbol) > -0.006 or len(chosen) < 2:
                chosen.append(symbol)
        # Hysteresis: a holding ranked just outside the cut with a
        # near-flat score is kept small instead of churned out and in.
        for symbol in ranking[5:6]:
            if symbol in state.positions and self.score(symbol) > -0.012:
                if symbol not in chosen:
                    chosen.append(symbol)
        result = {}
        for rank, symbol in enumerate(chosen):
            weight = RANK_WEIGHT[min(rank, len(RANK_WEIGHT) - 1)] * scale
            vol = self.tracks[symbol].volatility()
            if vol > 0.028:
                weight *= 0.68
            elif vol > 0.020:
                weight *= 0.85
            result[symbol] = min(weight, 0.19)
        return result

    # -- order helpers ----------------------------------------------
    def buy_order(self, state, symbol, notional):
        if notional <= 0:
            return None
        impact = state.impact_bps(symbol, notional)
        if impact is not None and impact > 45:
            # Shrink once toward a size the pool can absorb; if it is
            # still expensive, skip rather than donate the edge.
            notional = notional * 45 // max(impact, 1)
            if notional < state.equity * MIN_TRADE_FRACTION:
                return None
        notional = min(notional, state.weight_room(symbol))
        if notional < state.equity * MIN_TRADE_FRACTION:
            return None
        return {
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": int(notional),
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        }

    def sell_order(self, state, symbol, fraction):
        holding = state.positions.get(symbol)
        if holding is None or holding.qty <= 0:
            return None
        qty = holding.qty if fraction >= 0.999 else int(holding.qty * fraction)
        if qty <= 0:
            return None
        value = state.value(symbol, qty)
        if fraction < 0.999 and value < state.equity * MIN_TRADE_FRACTION:
            return None
        return {
            "side": "sell",
            "symbol": symbol,
            "qty": int(qty),
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        }

    def current_weight(self, state, symbol):
        holding = state.positions.get(symbol)
        if holding is None or state.equity <= 0:
            return 0.0
        return state.value(symbol, holding.qty) / state.equity

    # -- main callback ----------------------------------------------
    def on_batch(self, state, batch):
        for bar in batch.get("bars", []):
            symbol = bar.get("symbol")
            if symbol in self.tracks:
                self.tracks[symbol].update(state.seq, int(bar["c"]))
        if state.warming_up:
            return []
        tradable_index = state.seq - state.warmup_bars
        self.peak_equity = max(self.peak_equity, state.equity)
        orders = []

        # Opening basket: immediate, diversified, cash-buffered.
        if tradable_index == 0 and not state.positions:
            history = max((len(t.closes) for t in self.tracks.values()), default=0)
            if history >= 12:
                opening = self.targets(state, tradable_index)
            else:
                opening = dict(PRIOR_WEIGHT)
            spendable = max(0, state.cash - int(state.equity * CASH_BUFFER))
            for symbol in UNIVERSE:
                weight = opening.get(symbol, 0.0)
                if weight <= 0 or spendable <= 0:
                    continue
                notional = min(int(state.equity * weight), spendable)
                order = self.buy_order(state, symbol, notional)
                if order is not None:
                    orders.append(order)
                    spendable -= order["notional_quote_units"]
            self.last_rebalance = tradable_index
            self.orders_sent += len(orders)
            return orders[:16]

        # Emergency exits between rebalances: rare and decisive.
        for symbol in sorted(state.positions):
            track = self.tracks[symbol]
            holding = state.positions[symbol]
            value = state.value(symbol, holding.qty)
            gain = value / holding.cost - 1.0 if holding.cost > 0 else 0.0
            trend_break = (
                track.ema_slow
                and track.closes
                and track.closes[-1] < track.ema_slow * 0.97
                and track.ret(6) < -0.03
            )
            deep_loss = gain < -0.07 and self.score(symbol) < 0.0
            give_back = gain > 0.15 and track.ret(6) < -0.025
            if trend_break or deep_loss:
                order = self.sell_order(state, symbol, 1.0)
                if order is not None:
                    orders.append(order)
                    self.cooldown_until[symbol] = tradable_index + 8
            elif give_back:
                order = self.sell_order(state, symbol, 0.5)
                if order is not None:
                    orders.append(order)
        if orders:
            # Freed cash only arrives next bar; revisit soon to redeploy.
            self.follow_up_at = tradable_index + 2
            self.orders_sent += len(orders)
            return orders[:16]

        due = tradable_index - self.last_rebalance >= REBALANCE_EVERY
        follow_up = self.follow_up_at is not None and tradable_index >= self.follow_up_at
        if not (due or follow_up):
            return []
        self.follow_up_at = None
        self.last_rebalance = tradable_index

        target = self.targets(state, tradable_index)
        # Sells / trims first in the reply; their proceeds cannot fund
        # buys in the same reply, so buys below use only current cash.
        sold_any = False
        for symbol in sorted(state.positions):
            current = self.current_weight(state, symbol)
            wanted = target.get(symbol, 0.0)
            if wanted <= 0.0:
                order = self.sell_order(state, symbol, 1.0)
            elif current - wanted > TOLERANCE:
                order = self.sell_order(state, symbol, (current - wanted) / current)
            else:
                order = None
            if order is not None:
                orders.append(order)
                sold_any = True

        spendable = max(0, state.cash - int(state.equity * CASH_BUFFER))
        unfilled_gap = 0.0
        for symbol in sorted(target, key=lambda s: (-target[s], s)):
            current = self.current_weight(state, symbol)
            gap = target[symbol] - current
            if gap <= TOLERANCE and current > 0:
                continue
            if spendable <= 0 or tradable_index >= 69:
                unfilled_gap += max(gap, 0.0)
                continue
            notional = min(int(state.equity * max(gap, 0.0)), spendable)
            order = self.buy_order(state, symbol, notional)
            if order is not None:
                orders.append(order)
                spendable -= order["notional_quote_units"]
                unfilled_gap += max(
                    gap - order["notional_quote_units"] / max(state.equity, 1), 0.0
                )
            else:
                unfilled_gap += max(gap, 0.0)

        # Guardrail insurance: in a dead-flat tape the opening basket
        # plus one small, sensible rotation clears the trade minimum
        # without inventing churn earlier in the window.
        if tradable_index >= 40 and self.orders_sent + len(orders) < 10 and not orders:
            ranking = self.ranked(state)
            held = [s for s in ranking if s in state.positions]
            if held:
                weakest = held[-1]
                order = self.sell_order(state, weakest, 0.5)
                if order is not None:
                    orders.append(order)
                    sold_any = True
            if ranking and spendable > 0:
                strongest = ranking[0]
                order = self.buy_order(
                    state, strongest, min(int(state.equity * 0.05), spendable)
                )
                if order is not None:
                    orders.append(order)

        if sold_any and unfilled_gap > TOLERANCE and tradable_index < 66:
            # One follow-up visit after sale proceeds land, but only
            # when cash actually left a target gap unfilled; otherwise
            # the normal cadence is enough and churn stays low.
            self.follow_up_at = tradable_index + 2
        self.orders_sent += len(orders)
        return orders[:16]


class PrefixedStream:
    """Binary stream that replays one already-read line, then stdin."""

    def __init__(self, first_line, rest):
        self._first = first_line
        self._rest = rest

    def readline(self, size=-1):
        if self._first is not None:
            line, self._first = self._first, None
            return line
        return self._rest.readline(size)


def main():
    # A bare local run (terminal, or an empty pipe from a validator)
    # should exit cleanly instead of demanding the harness protocol.
    if sys.stdin.isatty():
        return 0
    first = sys.stdin.buffer.readline()
    if not first:
        return 0
    strategy = Strategy()
    makefun_bars.run(
        strategy.on_batch,
        input=PrefixedStream(first, sys.stdin.buffer),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
