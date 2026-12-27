# Solana 1H Bar Paper Sprint — a patient momentum basket

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7)
![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/yodalef/solana-paper-dec27-20261228/rank.svg)
![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/yodalef/solana-paper-dec27-20261228/reward.svg)

This entry trades a small basket of Solana-ecosystem symbols on hourly
bars for three days, with paper money only. The window it will finally
be judged on is unseen, so the design deliberately avoids anything that
could only work on one particular stretch of history: no fitted price
levels, no calendar tricks, no symbol-specific thresholds tuned to a
known outcome. What it has instead is a set of plain, defensible
habits — start diversified, follow measured strength, pay trading
costs rarely, leave broken trends promptly, and shrink when the
portfolio itself starts to hurt.

## Why start invested

A three-day hourly contest is only about seventy-two decisions long.
A strategy that waits a day for its indicators to "warm up" spends a
third of the contest in cash while a buy-and-hold baseline is already
exposed, and then has to earn back that head start before it earns
anything else. So the first tradable bar buys a basket immediately.
When there is no usable history yet, the opening weights lean toward
the names one would expect to be deeper and steadier (SOL and WETH
largest, the memecoins smallest) and total roughly eighty-six percent
of equity, leaving a cash buffer. When warm-up bars have provided
history, the opening basket is instead picked by the same scoring rule
used for the rest of the run, so the bot never holds a name its own
measurements already dislike just because it was first.

## How symbols are scored

Each symbol keeps its recent closes, a fast exponential moving average
of roughly six hours, and a slow one of roughly twenty hours. Those
horizons are chosen for the contest length: long enough that a single
noisy hour does not flip the book, short enough that a genuine turn is
visible while there is still time to act on it.

The score blends four things. The six-hour return captures what is
happening now; the twenty-four-hour return asks whether it is part of
a day-long move or a blip; the separation between the fast and slow
averages rewards an established, orderly trend rather than a vertical
spike; and the distance of price above the slow average adds a smaller
vote in the same direction. Against those, hourly volatility over the
last day is subtracted, because in a contest with a drawdown guardrail
a symbol that arrives at the same return by swinging twice as hard is
simply worse. The score is clipped so one extreme mover cannot
completely dominate the arithmetic.

Rankings sort by score and break ties alphabetically. That sounds
trivial, but it is part of determinism: two runs over the same bars
must produce byte-identical replies, and an unspecified tie-break is
exactly the kind of thing that quietly differs between runs.

## Portfolio shape and risk controls

At most five scored symbols are targeted, with rank weights running
from about eighteen percent down to twelve, each hard-capped below
nineteen percent — comfortably inside the venue's twenty-five percent
per-symbol cap, so ordinary price drift between rebalances should not
turn a legal position into a rejected order. A sixth, smaller slot
exists purely as hysteresis: a holding that has slipped just outside
the top five with a near-flat score is kept small rather than sold and
quite possibly bought back two rebalances later, paying fees both
ways for nothing.

Gross exposure is not fixed. It depends on breadth — how many symbols
currently score positively. In a broadly rising tape the basket runs
near its full weight; when only one or two names look healthy it runs
at a little over half; when nothing scores positively it keeps only a
small toe-hold, on the view that a violent reversal is possible but
should not be pre-paid at full size. On top of that, the bot tracks
its own peak equity and cuts exposure in steps as drawdown from that
peak passes roughly six, ten, and sixteen percent. The contest allows
twenty-five percent maximum drawdown; the point of stepping down early
is never to find out whether the last step would have been enough.

Volatile symbols are also sized down individually. A name whose recent
hourly volatility is high gets its target weight reduced before any
order is considered, which complements the volatility penalty already
inside the score: the score decides *whether* to hold something, the
sizing decides *how much* pain it is allowed to cause.

Finally, a ten percent cash buffer is treated as untouchable for buys.
Besides being dry powder, it matters mechanically: sale proceeds do
not fund buys in the same reply, so a bot that spends to zero can only
rotate by waiting. The buffer lets a strong new candidate be bought
while a weak holding is being sold, instead of serialising every
rotation across several bars.

## Trading cadence and costs

Every order pays a fee, modelled slippage, and price impact against
pool depth. On hourly bars those costs are the silent opponent: a
strategy that reshuffles on every bar needs a large real edge just to
stand still. So rebalancing happens at most every four bars, and even
then only when a position is outside a tolerance band of a few percent
of equity around its target. Small drift is ignored on purpose.

Buys also check the shim's estimate of price impact for the intended
size. If the impact is large, the order is shrunk once toward a size
the pool can absorb, and abandoned if what remains is too small to
matter. Maximum slippage bounds are set wider for sells than for buys:
missing an exit because the market moved is usually worse than paying
a little more to leave, whereas a missed buy merely means waiting for
the next rebalance.

When a rebalance sells something and cash genuinely left a target gap
unfilled, one follow-up visit is scheduled two bars later, after the
proceeds have landed. If nothing was left unfilled, no follow-up is
scheduled — the improvement that matters here is not visiting more
often, but visiting again only when there is unfinished business.

## Exits between rebalances

Waiting up to four bars is fine for drift, not for breakage. Between
rebalances the bot therefore watches held positions for three clear
events: price falling well below the slow average together with a
sharply negative six-hour return (a trend break), a loss beyond about
seven percent from cost while the score is negative (the original
reason for holding it is gone), or a large gain being handed back
quickly, which triggers selling half rather than watching the whole
move round-trip. A symbol sold on a trend break is put in cooldown
for several bars so the next rebalance cannot immediately buy back the
thing that just broke.

## End of window and the trade minimum

Late in the seventy-two-bar window, target exposure tapers and fresh
buys stop near the end: a position opened in the final hours has
little time to earn back its round-trip costs before everything is
flattened. The taper is gradual rather than a cliff, because the exact
bar count of a scored window is an assumption, not a promise.

The opening basket already places several trades. As insurance for a
dead-flat tape where nothing ever leaves its tolerance band, if the
bot reaches the second half of the window with too few orders sent, it
makes one small, sensible rotation — trimming its weakest holding and
adding to its strongest — rather than churning earlier for the sake of
a counter.

## Determinism and safety

The bot reads no clock, no environment variables, and no randomness.
Its only inputs are the hello, batch, and account messages from the
harness, delivered through the vendored `vendor/makefun_bars.py` shim,
which is copied from the competition kit as the kit instructs. All
state lives in memory: close histories, the two EMAs per symbol, peak
equity, cooldowns, and the rebalance schedule. Orders are capped well
below the per-bar order limit, buys respect the shim's remaining
weight room for each symbol, sells never exceed the held quantity, and
tiny orders below a minimum fraction of equity are skipped instead of
being sent to be rejected.

Run by hand in a terminal, or fed an empty pipe, the program exits
cleanly with status zero rather than demanding the harness protocol;
fed the protocol on stdin, it answers one reply per batch on stdout
and writes nothing else there.

## Running it

The entrypoint is `main.py` at the repository root and needs only
Python 3 with its standard library:

```sh
python3 main.py            # speaks the bars-replay protocol on stdin/stdout
echo -n "" | python3 main.py   # empty input: exits 0 immediately
```

For a scored local run, use the competition kit's local grader against
this repository, which replays the development window twice and
checks that the two action logs match byte for byte.

## What this bot is not

It is not a prediction machine and it does not pretend to know which
memecoin will move. It is a risk-shaped way of being exposed to
whatever strength the unseen window actually contains, while paying
for that exposure as rarely as possible and stepping back when the
evidence — breadth, trend, volatility, or its own drawdown — says the
exposure is no longer being paid for.
