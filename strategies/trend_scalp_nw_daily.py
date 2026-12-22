"""
strategies/trend_scalp_nw_daily.py
===================================
Relaxed "daily" variant of trend_scalp_nw: same entry logic and scalp
stop/target, but (a) not restricted to strong-trend/high-vol bars (only the
EMA alignment inside the strategy decides direction), (b) a wider NW-zone
tolerance, and (c) capped at 2 entries per day per index.

EXPERIMENT: more trades per day does NOT mean more profit. Judge it only
by the backtest summary (trades, win rate, profit factor, net P&L after
costs), never by the number of trades.
"""

from strategies.trend_scalp_nw import TrendScalpNW


class TrendScalpNWDaily(TrendScalpNW):
    name = "trend_scalp_nw_daily"
    market_type = "any"
    speed = "any"
    max_trades_per_day = 2

    def __init__(self, zone_tolerance_pct: float = 0.003):
        super().__init__(zone_tolerance_pct=zone_tolerance_pct)
