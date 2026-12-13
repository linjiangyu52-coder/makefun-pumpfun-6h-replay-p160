"""Dip-pyramid paper bot for the pump.fun 6h replay.

What the dev tape taught, in one paragraph: buying strength at market loses
-- fills land two slots after the decision, by which time a pumping curve has
usually topped, and wide slippage happily pays the top. The entries that
survive are crowd-confirmed coins (many distinct buyers, buy volume well
above sell volume, real reserves deep enough for a meaningful ticket under
the 1%-of-reserve cap) bought *on dips*: a tight 3% slippage bound turns
every order into a free option that only fills when the landing price is
close to the decision price, and pyramid adds only fire when price is at
least 4% below the position's average cost, up to a 30%-of-equity cap per
coin. Exits are layered tranches into strength (sell a quarter at +35%,
another at +80%, a third at +150%), a trailing stop on the remainder, a hard
stop at -40%, and stale eviction of small positions that went nowhere for
~600 slots so the five slots keep rotating into fresh candidates.

Guardrails: round trips of at least 0.01 SOL on at least 20 coins, drawdown
under 50%. Main tickets are far above 0.01 SOL; if the distinct-coin count
falls behind the pace needed for 20, a probe sleeve buys tiny 0.02 SOL
tickets on live, rising coins (only with at least two slots spare, never
pyramided, exited quickly) so the bar is met cheaply. Everything is decided
from the replay tape (slots, reserves, trade events): no clock, no
randomness, so both graded executions agree byte for byte. A mint with an
order in flight is never ordered again until the fill or rejection lands.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry bar (crowd-confirmed) -------------------------------------------
MIN_REAL_RESERVE = 8 * SOL
MIN_BUYERS = 18
MIN_BUY_SELL_RATIO = 2.0
MIN_RECENT_RATIO = 1.5
MIN_RUNUP = 1.5
MAX_RUNUP = 6.0
MAX_AGE_SLOTS = 3600
MIN_PEAK_FRACTION = 0.75        # not already collapsing from its peak
ENTRY_THROTTLE = 10             # slots between entry checks per mint

# --- sizing / pyramid --------------------------------------------------------
MIN_TICKET = 12_000_000         # 0.012 SOL, above the 0.01 guardrail
FIRST_TICKET_FRAC = 0.15        # of equity, and never above the order cap
CAP_FRAC = 0.30                 # max cost per coin, fraction of equity
ADD_BAND = 0.96                 # add only >=4% below average cost
ADD_EVERY = 5                   # slots between adds
SLIPPAGE_BPS = 300              # tight: fills only near the decision price

# --- exits -------------------------------------------------------------------
STOP_LOSS = 0.60
TRAIL_ARM = 2.0
TRAIL_GIVEBACK = 0.65
TRANCHES = ((2.5, 0.34), (1.8, 0.25), (1.35, 0.25))  # gain -> sell fraction
STALE_SLOTS = 600
STALE_GAIN = 1.10
STALE_MAX_FRAC = 0.10           # only evict small positions as stale
COOLDOWN = 300

# --- probe sleeve (guardrail pace) -------------------------------------------
PROBE_TICKET = 20_000_000       # 0.02 SOL
PROBE_MIN_RESERVE = 2 * SOL
PROBE_MIN_BUYERS = 6
PROBE_HOLD_SLOTS = 400
PROBE_TP = 1.20
PROBE_STOP = 0.85


class Coin:
    """Per-mint tape statistics accumulated from TradeEvents."""

    __slots__ = (
        "mint", "created_slot", "buyers", "buy_sol", "sell_sol", "trades",
        "first_price", "peak_price", "last_price", "last_trade_slot",
        "recent_buy_sol", "recent_sell_sol", "recent_slot",
    )

    def __init__(self, mint, slot):
        self.mint = mint
        self.created_slot = slot
        self.buyers = set()
        self.buy_sol = 0
        self.sell_sol = 0
        self.trades = 0
        self.first_price = None
        self.peak_price = 0.0
        self.last_price = 0.0
        self.last_trade_slot = slot
        self.recent_buy_sol = 0
        self.recent_sell_sol = 0
        self.recent_slot = slot


class Position:
    """Bookkeeping for one open (or pending) position."""

    __slots__ = ("mint", "entry_slot", "peak_price", "last_add_slot",
                 "seen_holding", "tranches_done", "probe")

    def __init__(self, mint, slot, probe=False):
        self.mint = mint
        self.entry_slot = slot
        self.peak_price = 0.0
        self.last_add_slot = slot
        self.seen_holding = False
        self.tranches_done = 0
        self.probe = probe


coins = {}
active = {}             # mints traded recently: the entry-scan universe
positions = {}
traded_mints = set()
cooldown_until = {}
last_entry_check = {}
start_slot = None


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def fresh_price():
    # A brand-new pump.fun curve: 30 SOL virtual quote, 1.073e15 token units.
    return 30 * SOL / 1_073_000_000_000_000


def observe(state, batch):
    global start_slot
    if start_slot is None:
        start_slot = batch["slot"]
    traded_now = set()
    for e in batch["events"]:
        mint = e["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(mint, e["slot"])
        kind = e["event"]
        if kind == "CreateEvent":
            coin.created_slot = e["slot"]
            coin.first_price = fresh_price()
        elif kind == "TradeEvent":
            amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            if e["slot"] - coin.recent_slot >= 150:
                coin.recent_buy_sol //= 4
                coin.recent_sell_sol //= 4
                coin.recent_slot = e["slot"]
            if e.get("is_buy"):
                coin.buyers.add(e.get("user"))
                coin.buy_sol += amount
                coin.recent_buy_sol += amount
            else:
                coin.sell_sol += amount
                coin.recent_sell_sol += amount
            coin.trades += 1
            coin.last_trade_slot = e["slot"]
            active[mint] = coin
            traded_now.add(mint)
            p = price_of(state.curves.get(mint))
            if p > 0:
                if coin.first_price is None:
                    coin.first_price = p
                coin.last_price = p
                if p > coin.peak_price:
                    coin.peak_price = p
    return traded_now


def equity(state):
    return state.cash + sum(h.cost_lamports for h in state.positions.values())


def entry_ok(coin, curve, slot):
    if curve is None or curve.complete:
        return False
    if curve.real_quote_reserves < MIN_REAL_RESERVE:
        return False
    age = slot - coin.created_slot
    if age < 5 or age > MAX_AGE_SLOTS:
        return False
    if len(coin.buyers) < MIN_BUYERS:
        return False
    if coin.buy_sol < MIN_BUY_SELL_RATIO * max(coin.sell_sol, 1):
        return False
    if coin.recent_buy_sol < MIN_RECENT_RATIO * max(coin.recent_sell_sol, 1):
        return False
    base = coin.first_price or fresh_price()
    runup = coin.last_price / base if base > 0 else 0.0
    if runup < MIN_RUNUP or runup > MAX_RUNUP:
        return False
    if coin.last_price < MIN_PEAK_FRACTION * coin.peak_price:
        return False
    return True


def probe_ok(coin, curve, slot):
    if curve is None or curve.complete:
        return False
    if curve.real_quote_reserves < PROBE_MIN_RESERVE:
        return False
    if slot - coin.created_slot > MAX_AGE_SLOTS:
        return False
    if len(coin.buyers) < PROBE_MIN_BUYERS:
        return False
    if coin.buy_sol < MIN_BUY_SELL_RATIO * max(coin.sell_sol, 1):
        return False
    if slot - coin.last_trade_slot > 90:
        return False
    base = coin.first_price or fresh_price()
    return 1.2 * base < coin.last_price < 4.0 * base


def on_batch(state, batch):
    traded_now = observe(state, batch)
    slot = batch["slot"]
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    eq = equity(state)
    orders = []
    max_orders = caps["max_orders_per_batch"]
    pending = {p.order["mint"] for p in state.pending.values()}

    # A rejected first buy leaves no holding and nothing pending: forget it.
    for f in batch.get("fills", []):
        if f.get("status") == "rejected" and f.get("side") == "buy":
            mint = f.get("mint")
            pos = positions.get(mint)
            if pos is not None and not pos.seen_holding \
                    and mint not in state.positions and mint not in pending:
                del positions[mint]

    # --- exits and pyramid adds ---------------------------------------------
    for mint in list(positions):
        pos = positions[mint]
        holding = state.positions.get(mint)
        if holding is not None and holding.token_amount > 0:
            pos.seen_holding = True
        else:
            if pos.seen_holding and mint not in pending:
                del positions[mint]
                cooldown_until[mint] = slot + COOLDOWN
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete or mint in pending:
            continue
        p = price_of(curve)
        if p <= 0:
            continue
        if p > pos.peak_price:
            pos.peak_price = p
        avg = holding.cost_lamports / holding.token_amount
        gain = p / avg if avg > 0 else 1.0
        held = slot - pos.entry_slot
        sell_frac = 0.0
        if pos.probe:
            if gain >= PROBE_TP or gain <= PROBE_STOP or held >= PROBE_HOLD_SLOTS:
                sell_frac = 1.0
        elif gain <= STOP_LOSS:
            sell_frac = 1.0
        elif gain >= TRAIL_ARM and p <= pos.peak_price * TRAIL_GIVEBACK:
            sell_frac = 1.0
        elif held >= STALE_SLOTS and gain < STALE_GAIN \
                and holding.cost_lamports < STALE_MAX_FRAC * eq:
            sell_frac = 1.0
        else:
            for i, (level, frac) in enumerate(TRANCHES):
                # TRANCHES is high-to-low; tranches_done counts from the low end.
                tier = len(TRANCHES) - i
                if gain >= level and pos.tranches_done < tier:
                    sell_frac = frac
                    pos.tranches_done = tier
                    break
        if sell_frac > 0:
            if len(orders) < max_orders and free >= tx:
                amount = int(holding.token_amount * sell_frac)
                if amount > 0:
                    orders.append({
                        "side": "sell", "mint": mint, "token_amount": amount,
                        "max_slippage_bps": SLIPPAGE_BPS,
                    })
                    free -= tx
                    pending.add(mint)
            continue
        # Pyramid add on a dip below average cost, up to the equity cap.
        target = CAP_FRAC * eq
        if not pos.probe and slot - pos.last_add_slot >= ADD_EVERY \
                and holding.cost_lamports < target and p <= avg * ADD_BAND \
                and len(orders) < max_orders:
            amount = min(state.max_buy_lamports(mint),
                         int(target - holding.cost_lamports))
            if amount >= MIN_TICKET and free >= amount + tx:
                orders.append({
                    "side": "buy", "mint": mint, "quote_lamports": amount,
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
                free -= amount + tx
                pos.last_add_slot = slot
                pending.add(mint)

    # --- entries --------------------------------------------------------------
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    slots_free -= sum(1 for o in orders
                      if o["side"] == "buy" and o["mint"] not in positions)
    elapsed = slot - (start_slot or slot)
    # 20 distinct coins by the end: probe if behind a 1-per-5000-slots pace.
    probe_mode = len(traded_mints) < 20 and elapsed > 30_000 \
        and len(traded_mints) * 5000 < elapsed
    if slots_free > 0 and len(orders) < max_orders:
        ranked = []
        for mint, coin in active.items():
            if mint in positions or mint in state.positions or mint in pending \
                    or slot < cooldown_until.get(mint, 0):
                continue
            if slot - last_entry_check.get(mint, -10**9) < ENTRY_THROTTLE:
                continue
            last_entry_check[mint] = slot
            curve = state.curves.get(mint)
            if entry_ok(coin, curve, slot):
                ranked.append((len(coin.buyers), mint, False))
            elif probe_mode and slots_free >= 2 and mint not in traded_mints \
                    and probe_ok(coin, curve, slot):
                ranked.append((0, mint, True))
        ranked.sort(key=lambda t: (-t[0], t[1]))
        for _score, mint, is_probe in ranked:
            if slots_free <= 0 or len(orders) >= max_orders:
                break
            if is_probe and slots_free < 2:
                continue
            ceiling = PROBE_TICKET if is_probe else int(FIRST_TICKET_FRAC * eq)
            amount = min(state.max_buy_lamports(mint), ceiling)
            if amount < MIN_TICKET or free < amount + tx:
                continue
            orders.append({
                "side": "buy", "mint": mint, "quote_lamports": amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            free -= amount + tx
            slots_free -= 1
            traded_mints.add(mint)
            positions[mint] = Position(mint, slot, probe=is_probe)

    if len(active) > 600:
        for mint in list(active):
            if mint not in positions and slot - active[mint].last_trade_slot > 900:
                del active[mint]
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
