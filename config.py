"""
config.py
=========
Single source of truth for every tunable parameter in the system.

IMPORTANT: This is a PAPER TRADING system. No real orders are ever placed.
All costs/slippage assumptions below are estimates you should review against
your actual broker's tariff sheet before trusting the numbers.
"""

import os
from datetime import time

# ---------------------------------------------------------------------------
# 1. CAPITAL & TRADING RULES
# ---------------------------------------------------------------------------
STARTING_CAPITAL = 20_000.0          # <-- change this to alter starting capital
PAPER_TRADING_ONLY = True            # hard safety flag, must stay True

INSTRUMENTS = ["NIFTY", "BANKNIFTY", "FINNIFTY"]

# Only long options are ever allowed. Do not add "SELL_CE" / "SELL_PE".
ALLOWED_ACTIONS = ["BUY_CE", "BUY_PE"]

TIMEFRAMES_MIN = [1, 5, 15, 30, 60]   # in minutes -- Yahoo Finance does NOT support a
                                        # 3-minute interval, so it's intentionally excluded
DEFAULT_TIMEFRAME_MIN = 5

INTRADAY_ONLY = True
SQUARE_OFF_TIME = time(15, 15)        # force-close all paper positions by this time
# Self-imposed safety budget for the ENTIRE live paper-trading loop's wall-
# clock runtime (see main.py's run_paper_trading_mode()). This exists
# because GitHub Actions' free tier hard-caps a single job at 360 minutes,
# and the full NSE session (market open to SQUARE_OFF_TIME above) is
# itself ~365 minutes if the job starts a few minutes before market open --
# already over that cap before counting setup time. Without this check,
# GitHub can kill the process mid-position, silently losing that trade
# (never recorded, never reported). Keep this comfortably under your
# workflow file's "paper-trade" job's timeout-minutes value.
PAPER_TRADE_MAX_RUNTIME_MINUTES = 335
MARKET_OPEN_TIME = time(9, 15)
MARKET_CLOSE_TIME = time(15, 30)
# Avoid the first few minutes of chop and last minutes of illiquidity
NO_NEW_ENTRY_AFTER = time(15, 0)
NO_NEW_ENTRY_BEFORE = time(9, 20)

MAX_OPEN_POSITIONS = 1

# ---------------------------------------------------------------------------
# 2. RISK MANAGEMENT
# ---------------------------------------------------------------------------
RISK_PER_TRADE_PCT = 0.015            # <-- 1.5% of available capital risked per trade
MAX_CAPITAL_DEPLOY_PCT = 0.35         # never deploy more than 35% of capital in one trade's premium
STOP_LOSS_PCT_OF_PREMIUM = 0.30       # SL = 30% loss on option premium
TARGET_PCT_OF_PREMIUM = 0.60          # Target = 60% gain on option premium
USE_TRAILING_STOP = True
TRAILING_STOP_TRIGGER_PCT = 0.35      # once premium up 35%, start trailing
TRAILING_STOP_GIVEBACK_PCT = 0.15     # trail 15% behind peak premium

MAX_DAILY_LOSS_PCT = 0.06             # 6% of starting capital -> stop trading for the day
MAX_CONSECUTIVE_LOSSES = 3
MAX_TRADES_PER_DAY = 4

MIN_RISK_REWARD_RATIO = 1.5           # target_risk_reward = TARGET_PCT / SL_PCT must be >= this

# ---------------------------------------------------------------------------
# 3. SLIPPAGE & TRADING COSTS  (kept fully visible, nothing hidden)
# ---------------------------------------------------------------------------
# Slippage expressed in index points is not meaningful for options premiums,
# so we model it as a % of premium on both entry and exit (worse fill than signal).
SLIPPAGE_PCT_OF_PREMIUM = 0.015       # 1.5% adverse slippage per fill (entry AND exit)
MIN_SLIPPAGE_RS_PER_LOT = 0.05        # floor, in Rs per unit premium

# Approximate discount-broker style charges for BUY options (India, 2025-26 era rates).
# These are ESTIMATES. Verify against your broker before relying on them.
BROKERAGE_PER_ORDER = 20.0            # flat Rs per executed order (or min(20, 0.03%*turnover))
BROKERAGE_PCT_OF_TURNOVER = 0.0003    # 0.03%
EXCHANGE_TXN_CHARGE_PCT = 0.00053     # approx NSE F&O options exchange charge on premium turnover
SEBI_CHARGES_PCT = 0.0000010          # Rs 10 / crore
STAMP_DUTY_BUY_PCT = 0.00003          # 0.003% on buy side only
GST_PCT = 0.18                        # 18% GST on (brokerage + exchange txn charge)
STT_SELL_PCT = 0.0625 / 100           # STT applies on SELL side of options (0.0625% of premium) -
                                       # charged when we square off / exercise; buy side = 0

# ---------------------------------------------------------------------------
# 4. OPTION SELECTION
# ---------------------------------------------------------------------------
STRIKE_SELECTION = "ATM"              # "ATM", "ITM1", "OTM1"
MAX_STRIKES_FROM_ATM = 1
MIN_DAYS_TO_EXPIRY = 0
MAX_DAYS_TO_EXPIRY = 7                # avoid far-dated illiquid monthly if a weekly exists
MAX_BID_ASK_SPREAD_PCT = 0.06         # reject if (ask-bid)/ltp > 6%
MIN_OPTION_LTP = 5.0                  # avoid near-worthless far OTM junk
MAX_OPTION_LTP_PCT_OF_CAPITAL = 0.5   # sanity check vs capital

# Simulated IV used ONLY for backtesting premium reconstruction (no free historical
# option data exists). This is clearly a MODEL ASSUMPTION, not real market IV.
BACKTEST_ASSUMED_IV = {
    "NIFTY": 0.13,
    "BANKNIFTY": 0.16,
    "FINNIFTY": 0.15,
}
BACKTEST_RISK_FREE_RATE = 0.07

# ---------------------------------------------------------------------------
# 5. SIGNAL QUALITY
# ---------------------------------------------------------------------------
MIN_SIGNAL_SCORE = 65                 # 0-100 scale, only trade signals scoring >= this

# ---------------------------------------------------------------------------
# 6. STRATEGY TOGGLES
# ---------------------------------------------------------------------------
ENABLED_STRATEGIES = {
    "vwap_ema_momentum": True,
    "opening_range_breakout": True,
    "trend_pullback": True,
    "mean_reversion": True,       # Strategy D -- sideways/range-bound markets only
    "trend_scalp_nw": True,       # Strategy E -- trend-only scalping using Nadaraya-Watson zones
    "trend_scalp_nw_daily": True, # Strategy E2 -- relaxed trend_scalp_nw, max 2 trades/day (experiment)
    "smc_zone_entry": True,       # Strategy F -- SMC order blocks + fair value gaps
    "combo_trend_vwap": True,     # Combo 1: Trend Pullback + VWAP Momentum (must both agree)
    "rsi_adx_nw": True,           # Combo 4: RSI+ADX (trending) / Nadaraya-Watson zone (sideways)
    "rsi_psar_reversal": True,    # Combo 5: RSI + Parabolic SAR reversal
    "supertrend_rsi": True,       # Combo 6: SuperTrend + RSI
    "combo_smc_nw": True,         # Combo 7: SMC Zone + Nadaraya-Watson (must both agree)
    "ema_price_action": True,     # Combo 8: EMA + candlestick price action
    "trendline_rsi": True,        # Combo 9: Trendlines + RSI
}

# SMC zones (order blocks, fair value gaps) are only meaningful on 15-min+
# charts -- on 1m/5m they tend to be noisy. This strategy is skipped for
# any timeframe below this threshold.
SMC_MIN_TIMEFRAME_MIN = 15

EMA_FAST_CANDIDATES = [5, 8, 9]
EMA_SLOW_CANDIDATES = [13, 21, 26]
ORB_RANGE_MINUTES_CANDIDATES = [15, 30]

BOLLINGER_WINDOW = 20
BOLLINGER_STD = 2.0
MEAN_REVERSION_RSI_OVERSOLD = 35
MEAN_REVERSION_RSI_OVERBOUGHT = 65

# Nadaraya-Watson envelope settings (used by trend_scalp_nw)
NW_BANDWIDTH = 8.0
NW_WINDOW = 120
NW_MULT = 2.5

# Scalping strategies intentionally use a tighter stop/target than the
# system default (STOP_LOSS_PCT_OF_PREMIUM / TARGET_PCT_OF_PREMIUM above),
# aiming for quick small moves rather than a large single target.
SCALP_STOP_LOSS_PCT = 0.12     # 12% loss on premium
SCALP_TARGET_PCT = 0.20        # 20% gain on premium (still >= MIN_RISK_REWARD_RATIO)

# Which timeframes to test in "python main.py backtest". Testing all 6 is
# thorough but slow (many more combinations); trim this list if a full run
# is taking too long in your environment (e.g. on a GitHub Actions runner).
BACKTEST_TIMEFRAMES_MIN = [5, 15]   # add 1, 30, 60 here for a full sweep (3m not supported by Yahoo)

# ---------------------------------------------------------------------------
# 7. DATABASE / LOGGING
# ---------------------------------------------------------------------------
DB_PATH = os.path.join(os.path.dirname(__file__), "db", "trading.db")
LOG_DIR = os.path.join(os.path.dirname(__file__), "logs")
LOG_LEVEL = "INFO"

# ---------------------------------------------------------------------------
# 8. TELEGRAM  (never hard-code secrets here — read from environment / .env)
# ---------------------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
TELEGRAM_ENABLED = bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)

# ---------------------------------------------------------------------------
# 8. LIVE OPTION-CHAIN DATA SOURCE (Angel One SmartAPI, optional)
# ---------------------------------------------------------------------------
# By default the system scrapes NSE's public (unofficial) option-chain
# endpoint -- see data/fetcher.py. That endpoint is frequently blocked/rate-
# limited from cloud/datacenter IPs (including GitHub Actions runners).
#
# If you have a free Angel One demat account, you can instead pull the live
# option chain via Angel One's official SmartAPI (authenticated, works fine
# from cloud IPs). To enable this, set ALL FOUR of the environment variables
# below (in your .env locally, or as GitHub repo Secrets for Actions):
#
#   ANGEL_API_KEY      -- from https://smartapi.angelone.in (create an app)
#   ANGEL_CLIENT_CODE   -- your Angel One login / client ID
#   ANGEL_PASSWORD      -- your Angel One MPIN (NOT your trading password)
#   ANGEL_TOTP_SECRET   -- the TOTP secret shown when you enable TOTP at
#                          https://smartapi.angelone.in/enable-totp
#                          (this is a one-time-shown secret string, NOT a
#                          6-digit code -- save it when you first see it)
#
# If any of these are missing, the system automatically falls back to the
# free NSE scraping method (data.fetcher.fetch_live_option_chain_nse).
ANGEL_API_KEY = os.environ.get("ANGEL_API_KEY", "")
# Accept ANGEL_CLIENT_CODE (documented name) or ANGEL_CLIENT_ID (a
# reasonable alternate name people naturally use) -- avoids a silent,
# hard-to-spot mismatch between what's in GitHub Secrets and what this
# code reads.
ANGEL_CLIENT_CODE = os.environ.get("ANGEL_CLIENT_CODE", "") or os.environ.get("ANGEL_CLIENT_ID", "")
ANGEL_PASSWORD = os.environ.get("ANGEL_PASSWORD", "")
ANGEL_TOTP_SECRET = os.environ.get("ANGEL_TOTP_SECRET", "")
ANGEL_ENABLED = bool(ANGEL_API_KEY and ANGEL_CLIENT_CODE and ANGEL_PASSWORD and ANGEL_TOTP_SECRET)

# Name shown at the top of every Telegram message this bot sends.
# Change this to whatever you'd like -- no code changes needed elsewhere.
BOT_DISPLAY_NAME = "📍 Nushi Index"

# ---------------------------------------------------------------------------
# 9. DATA SOURCES
# ---------------------------------------------------------------------------
# Free historical index OHLC via yfinance. Symbols map to Yahoo tickers.
YFINANCE_SYMBOLS = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "FINNIFTY": "NIFTY_FIN_SERVICE.NS",   # best-effort; may not always have intraday history
}

# yfinance intraday history is limited by Yahoo (e.g. 1m data only for last ~7 days,
# other intraday intervals for last ~60 days). This is a genuine free-tier limitation,
# not a bug — see README for details.
