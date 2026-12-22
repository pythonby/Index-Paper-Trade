"""
main.py
=======
Entry point for the paper-trading system.

Usage:
    python main.py backtest        # run full backtest + walk-forward validation
    python main.py paper           # start the live paper-trading loop (simulated only)
    python main.py status          # print the first-run status block and exit

See README.md for full setup instructions.
"""

import sys
import time
import argparse
import logging
import datetime as dt

from utils.timeutils import now_ist, today_ist, is_trading_day

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv not installed; fall back to real OS environment variables

import config
from db import database
from data.fetcher import fetch_index_history, DataFeedError
from backtest.engine import prepare_dataframe, run_backtest
from validation.walkforward import rolling_walk_forward, summarize_folds
from reports.performance import compute_metrics, build_comparison_table, build_telegram_summary, is_robust, format_daily_report, format_period_report
from reports.csv_log import write_backtest_summary_csv, write_backtest_summary_xlsx
from strategies.vwap_ema_momentum import VwapEmaMomentum
from strategies.opening_range_breakout import OpeningRangeBreakout
from strategies.trend_pullback import TrendPullback
from strategies.mean_reversion import MeanReversion
from strategies.trend_scalp_nw import TrendScalpNW
from strategies.trend_scalp_nw_daily import TrendScalpNWDaily
from strategies.smc_zone_entry import SMCZoneEntry
from strategies.composite import CompositeAnd
from strategies.rsi_adx_nw import RsiAdxNW
from strategies.rsi_psar_reversal import RsiPsarReversal
from strategies.supertrend_rsi import SupertrendRsi
from strategies.ema_price_action import EmaPriceAction
from strategies.trendline_rsi import TrendlineRsi
from paper_trading.engine import PaperTradingEngine
from notify import telegram


def setup_logging():
    import os
    os.makedirs(config.LOG_DIR, exist_ok=True)
    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(f"{config.LOG_DIR}/system.log"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def print_first_run_status():
    print("=" * 70)
    print("NSE INDEX OPTIONS PAPER-TRADING SYSTEM")
    print("=" * 70)
    print(f"Current date/time      : {now_ist()}")
    now_t = now_ist().time()
    market_open = is_trading_day() and (config.MARKET_OPEN_TIME <= now_t <= config.MARKET_CLOSE_TIME)
    print(f"Market status           : {'OPEN' if market_open else 'CLOSED'}"
          f"{' (weekend)' if not is_trading_day() else ''}")
    print(f"Available capital       : Rs {config.STARTING_CAPITAL:,.2f}")
    print(f"Enabled strategies      : {[k for k, v in config.ENABLED_STRATEGIES.items() if v]}")
    print(f"Data-feed status        : Not yet checked (checked on first poll)")
    print(f"Slippage configuration  : {config.SLIPPAGE_PCT_OF_PREMIUM*100:.2f}% of premium per fill "
          f"(min Rs{config.MIN_SLIPPAGE_RS_PER_LOT})")
    print(f"Cost configuration      : brokerage Rs{config.BROKERAGE_PER_ORDER}/order "
          f"(or {config.BROKERAGE_PCT_OF_TURNOVER*100:.3f}% whichever lower), "
          f"exchange {config.EXCHANGE_TXN_CHARGE_PCT*100:.4f}%, GST {config.GST_PCT*100:.0f}%, "
          f"STT {config.STT_SELL_PCT*100:.4f}% (sell side)")
    print(f"Risk per trade          : {config.RISK_PER_TRADE_PCT*100:.2f}% of available capital")
    print(f"Max daily loss          : {config.MAX_DAILY_LOSS_PCT*100:.1f}% of starting capital "
          f"(Rs {config.STARTING_CAPITAL*config.MAX_DAILY_LOSS_PCT:.2f})")
    print(f"Max trades/day          : {config.MAX_TRADES_PER_DAY}")
    print(f"Max consecutive losses  : {config.MAX_CONSECUTIVE_LOSSES}")
    print(f"Min signal score        : {config.MIN_SIGNAL_SCORE}/100")
    print(f"Telegram configured     : {'YES' if config.TELEGRAM_ENABLED else 'NO (set TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID in .env)'}")
    print(f"Angel One configured     : {'YES (longer history + cloud-safe option chain)' if config.ANGEL_ENABLED else 'NO (falling back to free yfinance/NSE -- see config.py section 8)'}")
    print("=" * 70)
    print("PAPER TRADING ONLY. No real-money orders will ever be placed.")
    print("=" * 70)


def build_strategy_set(timeframe_min: int = None):
    """
    timeframe_min: if provided, strategies that are restricted to certain
    timeframes (e.g. SMC zones, which need 15min+) are only included when
    appropriate. Pass None to get every enabled strategy regardless of
    timeframe (used by generic/status contexts).
    """
    strategies = []
    if config.ENABLED_STRATEGIES.get("vwap_ema_momentum"):
        strategies.append(VwapEmaMomentum())
    if config.ENABLED_STRATEGIES.get("opening_range_breakout"):
        strategies.append(OpeningRangeBreakout(range_minutes=config.ORB_RANGE_MINUTES_CANDIDATES[0]))
    if config.ENABLED_STRATEGIES.get("trend_pullback"):
        strategies.append(TrendPullback())
    if config.ENABLED_STRATEGIES.get("mean_reversion"):
        strategies.append(MeanReversion())
    if config.ENABLED_STRATEGIES.get("trend_scalp_nw"):
        strategies.append(TrendScalpNW())
    if config.ENABLED_STRATEGIES.get("trend_scalp_nw_daily"):
        strategies.append(TrendScalpNWDaily())
    if config.ENABLED_STRATEGIES.get("smc_zone_entry"):
        if timeframe_min is None or timeframe_min >= config.SMC_MIN_TIMEFRAME_MIN:
            strategies.append(SMCZoneEntry())
    if config.ENABLED_STRATEGIES.get("combo_trend_vwap"):
        strategies.append(CompositeAnd([TrendPullback(), VwapEmaMomentum()], name="combo_trend_vwap"))
    if config.ENABLED_STRATEGIES.get("rsi_adx_nw"):
        strategies.append(RsiAdxNW())
    if config.ENABLED_STRATEGIES.get("rsi_psar_reversal"):
        strategies.append(RsiPsarReversal())
    if config.ENABLED_STRATEGIES.get("supertrend_rsi"):
        strategies.append(SupertrendRsi())
    if config.ENABLED_STRATEGIES.get("combo_smc_nw"):
        if timeframe_min is None or timeframe_min >= config.SMC_MIN_TIMEFRAME_MIN:
            strategies.append(CompositeAnd([SMCZoneEntry(), TrendScalpNW()], name="combo_smc_nw"))
    if config.ENABLED_STRATEGIES.get("ema_price_action"):
        strategies.append(EmaPriceAction())
    if config.ENABLED_STRATEGIES.get("trendline_rsi"):
        strategies.append(TrendlineRsi())
    return strategies


def run_backtest_mode(timeframe_arg: str = None, index_arg: str = None, send_telegram: bool = True):
    print_first_run_status()

    if timeframe_arg is None or timeframe_arg == "default":
        timeframes = config.BACKTEST_TIMEFRAMES_MIN
    elif timeframe_arg == "all":
        timeframes = config.TIMEFRAMES_MIN
    else:
        timeframes = [int(timeframe_arg)]

    if index_arg is None or index_arg == "all":
        instruments = config.INSTRUMENTS
    else:
        instruments = [index_arg.upper()]

    print(f"\nStarting backtest across instruments {instruments} x timeframes {timeframes} x strategies...\n")
    if timeframes == config.TIMEFRAMES_MIN and instruments == config.INSTRUMENTS:
        print("⚠️  WARNING: --timeframe all --index all, WITH Angel One's ~1-year history, is too "
              "slow to finish inside a single GitHub Actions job (free tier hard-caps a job at 360 "
              "minutes) -- a run this wide has been observed to still be running past 5h40m. Prefer "
              "narrowing to one index OR one timeframe per manual run; the scheduled daily run already "
              "defaults to a single timeframe for this reason.\n")
    print("(Testing more timeframes/instruments/EMA combinations takes longer -- use --timeframe "
          "and --index to narrow a run, or 'all' for a full sweep.)\n")

    all_results = {}
    # Tracks the single best-net-P&L combo per index (with >=5 trades, so a
    # 1-2 trade fluke can't "win") -- used to build reports/
    # latest_backtest_dashboard.xlsx with a real monthly/weekly/daily
    # returns grid from actual backtest trade dates, same layout as the
    # live dashboard.
    _MIN_TRADES_FOR_DASHBOARD = 5
    best_by_index = {}  # index_name -> {"net_pnl":..., "label":..., "trades":[...]}
    any_robust = False

    strategy_registry = [
        (lambda: [VwapEmaMomentum()], "vwap_ema_momentum"),
        (lambda: [OpeningRangeBreakout()], "opening_range_breakout"),
        (lambda: [TrendPullback()], "trend_pullback"),
        (lambda: [MeanReversion()], "mean_reversion"),
        (lambda: [TrendScalpNW()], "trend_scalp_nw"),
        (lambda: [TrendScalpNWDaily()], "trend_scalp_nw_daily"),
        (lambda: [SMCZoneEntry()], "smc_zone_entry"),
        (lambda: [CompositeAnd([TrendPullback(), VwapEmaMomentum()], name="combo_trend_vwap")], "combo_trend_vwap"),
        (lambda: [RsiAdxNW()], "rsi_adx_nw"),
        (lambda: [RsiPsarReversal()], "rsi_psar_reversal"),
        (lambda: [SupertrendRsi()], "supertrend_rsi"),
        (lambda: [CompositeAnd([SMCZoneEntry(), TrendScalpNW()], name="combo_smc_nw")], "combo_smc_nw"),
        (lambda: [EmaPriceAction()], "ema_price_action"),
        (lambda: [TrendlineRsi()], "trendline_rsi"),
    ]

    # These strategies don't reference ema_fast/ema_slow at all -- testing
    # them once per EMA combo (9x) was pure wasted compute producing
    # identical duplicate rows every time. Test each of these exactly ONCE
    # per (index, timeframe) instead, using the first valid EMA combo just
    # to build the indicator dataframe (the EMA values themselves are unused).
    EMA_INDEPENDENT_STRATEGIES = {"mean_reversion", "rsi_psar_reversal", "supertrend_rsi"}
    already_tested_independent = set()

    for index_name in instruments:
        for timeframe_min in timeframes:
            if config.ANGEL_ENABLED:
                # Angel One's historical API isn't capped at Yahoo's free-tier
                # limits -- pull much more history so each strategy/EMA/
                # timeframe combination gets a meaningful number of trades to
                # judge instead of 1-4. 1m candles are heavier to fetch/store
                # so kept shorter; everything else gets ~1 year.
                period = "90d" if timeframe_min == 1 else "365d"
            else:
                period = "7d" if timeframe_min == 1 else "60d"
            try:
                raw_df = fetch_index_history(index_name, timeframe_min, period=period)
            except DataFeedError as e:
                print(f"[{index_name} {timeframe_min}m] Could not fetch historical data: {e}")
                print(f"[{index_name} {timeframe_min}m] Skipping -- see README for free-data-source limitations.")
                continue

            if len(raw_df) < 60:
                print(f"[{index_name} {timeframe_min}m] Not enough bars ({len(raw_df)}) for a "
                      f"meaningful backtest at this timeframe -- skipping.")
                continue

            for ema_fast in config.EMA_FAST_CANDIDATES:
                for ema_slow in config.EMA_SLOW_CANDIDATES:
                    if ema_fast >= ema_slow:
                        continue

                    df = prepare_dataframe(raw_df, ema_fast, ema_slow, config.ORB_RANGE_MINUTES_CANDIDATES[0])

                    for strat_builder, strat_name in strategy_registry:
                        if not config.ENABLED_STRATEGIES.get(strat_name):
                            continue
                        if strat_name in ("smc_zone_entry", "combo_smc_nw") and timeframe_min < config.SMC_MIN_TIMEFRAME_MIN:
                            continue  # SMC zones only tested on 15min+ (see config.SMC_MIN_TIMEFRAME_MIN)

                        independent_key = (index_name, timeframe_min, strat_name)
                        if strat_name in EMA_INDEPENDENT_STRATEGIES:
                            if independent_key in already_tested_independent:
                                continue  # already tested this strategy for this index/timeframe -- skip duplicate
                            already_tested_independent.add(independent_key)
                            label = strat_name  # no "(EMAx/y)" suffix since EMA is irrelevant to this strategy
                        else:
                            label = f"{strat_name} (EMA{ema_fast}/{ema_slow})"

                        folds = rolling_walk_forward(df, index_name, strat_builder, timeframe_min)
                        fold_summary = summarize_folds(folds)

                        full_result = run_backtest(df, index_name, strat_builder(), timeframe_min)
                        metrics = compute_metrics(full_result.trades, full_result.equity_curve, config.STARTING_CAPITAL)

                        key = (label, index_name, timeframe_min)
                        metrics["walk_forward_robust"] = fold_summary["overall_robust"]
                        all_results[key] = metrics

                        if metrics.get("num_trades", 0) >= _MIN_TRADES_FOR_DASHBOARD:
                            net = metrics.get("net_pnl", 0)
                            cur_best = best_by_index.get(index_name)
                            if cur_best is None or net > cur_best["net_pnl"]:
                                best_by_index[index_name] = {
                                    "net_pnl": net, "label": f"{label} [{timeframe_min}m]",
                                    "trades": full_result.trades,
                                }

                        if fold_summary["overall_robust"]:
                            any_robust = True
                        print(f"[{index_name} {timeframe_min}m] {label}: "
                              f"{metrics['num_trades']} trades, net Rs{metrics['net_pnl']}, "
                              f"walk-forward robust={fold_summary['overall_robust']} ({fold_summary['reason']})")

    print("\n" + "=" * 100)
    print("STRATEGY COMPARISON TABLE")
    print("=" * 100)
    comparison_table = build_comparison_table(all_results)
    print(comparison_table)

    # Full table (every combination tested, not just Telegram's top-15) written
    # to reports/latest_backtest_summary.csv -- committed back to the repo by
    # the GitHub Actions workflow so it's viewable as a clean table straight
    # on github.com, no screenshots or Telegram scrolling needed.
    csv_rows = []
    for (label, index_name, timeframe_min), m in all_results.items():
        if "(EMA" in label:
            strat_name, ema_part = label.split(" (EMA", 1)
            ema_part = "EMA" + ema_part.rstrip(")")
        else:
            strat_name, ema_part = label, ""
        pf = m.get("profit_factor")
        csv_rows.append({
            "Strategy": strat_name, "EMA": ema_part, "Index": index_name,
            "Timeframe": f"{timeframe_min}m", "Trades": m.get("num_trades", 0),
            "Win Rate %": m.get("win_rate", 0), "Profit Factor": pf if pf is not None else "inf",
            "Net P&L": m.get("net_pnl", 0),
            "Walk-Forward Robust": "YES" if m.get("walk_forward_robust") else "NO",
        })
    csv_rows.sort(key=lambda r: r["Net P&L"] if isinstance(r["Net P&L"], (int, float)) else -1e18, reverse=True)
    write_backtest_summary_csv(csv_rows)
    write_backtest_summary_xlsx(csv_rows)

    # Build reports/latest_backtest_dashboard.xlsx: the same monthly/weekly/
    # daily returns-grid + statistics layout as the live dashboard, but from
    # each index's single best-performing backtest combo (>=5 trades) so
    # there's finally a grid-style view of the much larger backtest sample
    # instead of waiting weeks for live trades to accumulate.
    try:
        from reports.dashboard import generate_backtest_dashboard
        best_trades_by_index, labels_by_index = {}, {}
        for index_name, info in best_by_index.items():
            adapted = []
            for t in info["trades"]:
                entry_time = str(t.get("entry_time", ""))
                try:
                    d = dt.datetime.strptime(entry_time[:10], "%Y-%m-%d").date()
                except ValueError:
                    continue
                capital_used = t.get("entry_execution_price", 0.0) * t.get("quantity", 0)
                net = t.get("net_pnl", 0.0)
                adapted.append({
                    "_date": d, "_net": net,
                    "_costs": t.get("slippage_cost", 0.0) + t.get("charges", 0.0),
                    "_capital_used": capital_used,
                    "_pct": (net / capital_used * 100) if capital_used else 0.0,
                    "Index": index_name,
                })
            adapted.sort(key=lambda r: r["_date"])
            best_trades_by_index[index_name] = adapted
            labels_by_index[index_name] = info["label"]
        generate_backtest_dashboard(best_trades_by_index, labels_by_index)
        print("Backtest dashboard written: reports/latest_backtest_dashboard.xlsx")

        # NOTE: dashboard.xlsx itself is intentionally NOT regenerated here.
        # backtest and paper-trade run as PARALLEL GitHub Actions jobs --
        # if both tried to build+push the combined dashboard.xlsx, whichever
        # pushed last would silently clobber the other's data with a stale
        # version (a real bug this project hit). A separate "combine-
        # dashboard" job, which runs only after BOTH finish (see the
        # workflow file), builds it exactly once from a fresh checkout that
        # has both sides' data.
        from reports.csv_log import write_backtest_best_trades_csv
        write_backtest_best_trades_csv(best_trades_by_index, labels_by_index)
        print("backtest_best_trades.csv written (combine-dashboard job builds dashboard.xlsx).")
    except Exception as e:
        print(f"Could not build latest_backtest_dashboard.xlsx (non-fatal): {e}")

    print("\n" + "=" * 100)
    if any_robust:
        robust_keys = sorted(all_results.items(), key=lambda kv: (kv[1]["net_pnl"] or -1e18), reverse=True)[:3]
        selection_lines = ["SELECTED STRATEGIES (top robust candidates by net P&L, capped at 3):"]
        for key, m in robust_keys:
            line = (f"  - {key[0]} on {key[1]}: net Rs{m['net_pnl']}, PF={m['profit_factor']}, "
                    f"win rate={m['win_rate']}%")
            print(line)
            selection_lines.append(line)
        selection_text = "\n".join(selection_lines)
    else:
        selection_text = ("NO PROFITABLE STRATEGY FOUND UNDER CURRENT TEST CONDITIONS.\n"
                           "(All tested configurations either lost money after realistic costs/slippage,\n"
                           " or failed walk-forward out-of-sample validation. See table below.)")
        print(selection_text)
    print("=" * 100)

    if send_telegram:
        telegram_summary = f"{selection_text}\n\n{build_telegram_summary(all_results)}"
        try:
            telegram.send_backtest_summary(telegram_summary)
        except telegram.TelegramError:
            logging.getLogger("main").warning("Could not send backtest summary to Telegram (still printed above/in logs).")
    else:
        # Used when this is one shard of a multi-index matrix run (see
        # .github/workflows/backtest.yml) -- sending a per-shard (single
        # index) Telegram message would be noisy and confusing alongside
        # the ONE combined summary the "combine" job sends afterward.
        print("send_telegram=False: skipping this shard's own Telegram message "
              "(the combine job sends one combined summary for all shards).")


def _compute_and_send_period_report(period_label: str, trades: list):
    """Shared helper: computes equity/drawdown for a list of trades and
    sends the Telegram report. Used by both the per-timeframe daily report
    and the weekly/monthly reports below."""
    running = config.STARTING_CAPITAL
    peak = running
    max_dd = 0.0
    strategy_pnls = {}
    for t in trades:
        running += t["net_pnl"]
        peak = max(peak, running)
        max_dd = max(max_dd, peak - running)
        strategy_pnls[t["strategy"]] = strategy_pnls.get(t["strategy"], 0.0) + t["net_pnl"]

    report_text = format_period_report(
        period_label,
        starting_capital=config.STARTING_CAPITAL,
        ending_capital=round(running, 2),
        trades=trades,
        max_drawdown=round(max_dd, 2),
        strategy_pnls=strategy_pnls,
    )
    print(report_text)
    try:
        telegram.send_daily_report(report_text)
    except telegram.TelegramError:
        logging.getLogger("main").warning(f"Could not send {period_label} report to Telegram (logged locally instead).")


def _send_end_of_day_report():
    """Pulls today's paper trades from the DB and sends a SEPARATE Telegram
    report per timeframe (never mixed together) -- e.g. a 5m report and a
    15m report are two distinct messages, each showing only that
    timeframe's own trades/P&L. Called both on square-off and on graceful
    shutdown.

    IMPORTANT: the weekly/monthly report checks run regardless of whether
    TODAY had any trades -- they aggregate the whole week/month, which can
    have trades from earlier days even on a zero-trade Friday. Gating them
    behind "today had trades" would silently skip that week/month's report
    forever (this was a real bug -- fixed)."""
    today_str = today_ist().isoformat()
    all_trades = database.fetch_trades(mode="paper_live")
    todays_trades = [t for t in all_trades if str(t.get("entry_time", "")).startswith(today_str)]

    if not todays_trades:
        print("No trades were taken today; skipping daily report.")
    else:
        by_timeframe = {}
        for t in todays_trades:
            tf = t.get("timeframe_min", "?")
            by_timeframe.setdefault(tf, []).append(t)
        for tf, trades in sorted(by_timeframe.items(), key=lambda kv: (kv[0] is None, kv[0])):
            _compute_and_send_period_report(f"DAILY ({tf}m)", trades)

    _maybe_send_weekly_report()
    _maybe_send_monthly_report()

    # NOTE: dashboard.xlsx is intentionally NOT regenerated here -- see the
    # matching note in run_backtest_mode() for why (parallel-job race
    # condition). trade_log.csv (already written per-trade by paper_trading/
    # engine.py) is all this job needs to contribute; a separate "combine-
    # dashboard" workflow job builds dashboard.xlsx once both jobs finish.


def _entry_date(trade: dict):
    import datetime as _dt
    return _dt.date.fromisoformat(str(trade.get("entry_time", ""))[:10])


def _send_period_report(period_label: str, start_date, end_date):
    """Aggregates all paper trades in [start_date, end_date] (inclusive) and
    sends a SEPARATE Telegram summary per timeframe. Used for weekly and
    monthly reports."""
    all_trades = database.fetch_trades(mode="paper_live")
    period_trades = []
    for t in all_trades:
        try:
            ed = _entry_date(t)
        except ValueError:
            continue
        if start_date <= ed <= end_date:
            period_trades.append(t)

    if not period_trades:
        print(f"No trades found for {period_label} period ({start_date} to {end_date}); skipping report.")
        return

    by_timeframe = {}
    for t in period_trades:
        tf = t.get("timeframe_min", "?")
        by_timeframe.setdefault(tf, []).append(t)

    for tf, trades in sorted(by_timeframe.items(), key=lambda kv: (kv[0] is None, kv[0])):
        _compute_and_send_period_report(f"{period_label} ({tf}m)", trades)


def _maybe_send_weekly_report():
    """Sends a weekly summary only when today is Friday (last trading day of
    the week), covering Monday through today."""
    import datetime as _dt
    today = today_ist()
    if today.weekday() != 4:  # 0=Monday ... 4=Friday
        return
    week_start = today - _dt.timedelta(days=today.weekday())
    _send_period_report("WEEKLY", week_start, today)


def _maybe_send_monthly_report():
    """Sends a monthly summary only when today is the last trading day
    before the month changes (i.e. tomorrow is a new month)."""
    import datetime as _dt
    today = today_ist()
    tomorrow = today + _dt.timedelta(days=1)
    if tomorrow.month == today.month:
        return  # not the last day of the month yet
    month_start = today.replace(day=1)
    _send_period_report("MONTHLY", month_start, today)


def run_paper_trading_mode(timeframe_arg: str = None, index_arg: str = None):
    """
    timeframe_arg:
        None / "default" -> uses config.DEFAULT_TIMEFRAME_MIN (single timeframe, as before)
        "all"             -> runs one independent engine per (index, timeframe) combination
        "<number>"        -> runs that single timeframe only, e.g. "15"

    index_arg:
        None / "all" -> runs every instrument in config.INSTRUMENTS
        "<NAME>"      -> runs only that one instrument, e.g. "NIFTY"

    NOTE on combining "all" timeframe with multiple indices: each (index, timeframe)
    pair is treated as its own independent bot instance, each individually respecting
    MAX_OPEN_POSITIONS=1 for ITSELF. This means running all 6 timeframes for all 3
    indices could have up to 18 positions open at once (one per combination) -- this
    is a deliberate trade-off to let you compare timeframes/indices live, not a
    violation of the "1 position" rule within any single strategy/timeframe instance.
    If you want a strict single global position, run one index and one timeframe at a time.
    """
    print_first_run_status()
    database.init_db()

    if timeframe_arg is None or timeframe_arg == "default":
        timeframes_to_run = [config.DEFAULT_TIMEFRAME_MIN]
    elif timeframe_arg == "all":
        timeframes_to_run = config.TIMEFRAMES_MIN
    else:
        timeframes_to_run = [int(timeframe_arg)]

    if index_arg is None or index_arg == "all":
        instruments_to_run = config.INSTRUMENTS
    else:
        instruments_to_run = [index_arg.upper()]

    if len(timeframes_to_run) > 1 or len(instruments_to_run) > 1:
        print(f"\n⚠️  Running {len(instruments_to_run)} instrument(s) x {len(timeframes_to_run)} "
              f"timeframe(s) = {len(instruments_to_run) * len(timeframes_to_run)} independent engines. "
              f"See the note in run_paper_trading_mode() docstring about position limits.\n")

    engines = []
    for index_name in instruments_to_run:
        for tf in timeframes_to_run:
            strategies = build_strategy_set(tf)
            engines.append(PaperTradingEngine(index_name, strategies, tf))

    print(f"\nStarting live paper-trading loop for {len(engines)} engine(s) "
          f"({instruments_to_run} x {timeframes_to_run}). Press Ctrl+C to stop safely.\n")

    if not is_trading_day():
        print(f"Today ({today_ist()}) is a weekend -- NSE is closed. Exiting immediately "
              f"instead of idling. (This does not account for NSE holidays on weekdays; "
              f"the live data-feed's own stale-data checks catch those.)")
        return

    try:
        job_start = now_ist()
        # GitHub Actions free-tier hard-caps a single job at 360 minutes --
        # and the full NSE session (9:15 to the 15:15 square-off) is itself
        # ~365 minutes from a job that starts a few minutes before market
        # open, which is ALREADY over that cap before counting Python/
        # dependency setup time. Relying only on the clock-time square-off
        # check above is therefore not safe: GitHub can kill this process
        # with SIGTERM/SIGKILL before 15:15 ever arrives, and a position
        # still open at that instant is simply LOST -- never recorded, never
        # reported, capital impact never accounted for (a real bug this
        # project hit). This self-imposed wall-clock budget forces a clean,
        # reported square-off well before that can happen. Keep this safely
        # under the paper-trade job's timeout-minutes in the workflow file.
        max_runtime_minutes = config.PAPER_TRADE_MAX_RUNTIME_MINUTES
        while True:
            now_t = now_ist().time()
            elapsed_minutes = (now_ist() - job_start).total_seconds() / 60
            if elapsed_minutes >= max_runtime_minutes:
                for eng in engines:
                    eng.force_square_off_all(
                        f"Self-imposed runtime budget ({max_runtime_minutes} min) reached -- "
                        f"exiting before GitHub Actions' own job timeout can kill the process "
                        f"mid-position (see config.PAPER_TRADE_MAX_RUNTIME_MINUTES)."
                    )
                print(f"Runtime budget of {max_runtime_minutes} min reached ({elapsed_minutes:.0f} min elapsed). "
                      f"Squaring off and exiting cleanly before GitHub's own job timeout can.")
                _send_end_of_day_report()
                break

            if now_t >= config.SQUARE_OFF_TIME:
                for eng in engines:
                    eng.force_square_off_all("End-of-day square-off")
                print("Market square-off time reached. Sending daily report and exiting.")
                _send_end_of_day_report()
                break

            if now_t < config.MARKET_OPEN_TIME:
                print(f"Waiting for market open ({config.MARKET_OPEN_TIME})... current time {now_t}")
                time.sleep(30)
                continue

            for eng in engines:
                try:
                    eng.poll_once()
                except Exception as e:
                    logging.getLogger("main").exception("Unhandled error in poll_once for %s: %s",
                                                          eng.index_name, e)
                    telegram.send_alert(f"Unhandled error for {eng.index_name}: {e}. "
                                         f"Halting that instrument's trading until restarted.")
                    eng.halted = True

            # If every engine has hit a fail-safe halt (data feed issue, error, etc.),
            # there is nothing productive left to do today. Exit now instead of idling
            # in 30-second polls until square-off -- this avoids burning through free
            # GitHub Actions minutes (and the platform's hard 6-hour job cap) for no
            # reason. A halted engine will simply try again fresh on the next scheduled run.
            all_halted = all(
                eng.halted or (eng.risk_state is not None and eng.risk_state.trading_halted)
                for eng in engines
            )
            if all_halted:
                print("\nAll engines are halted (fail-safe or risk limit) -- nothing further "
                      "can happen today. Exiting early instead of idling until square-off.")
                _send_end_of_day_report()
                break

            time.sleep(30)  # poll interval
    except KeyboardInterrupt:
        print("\nShutdown requested. Squaring off any open paper positions safely...")
        for eng in engines:
            eng.force_square_off_all("Manual shutdown")
        _send_end_of_day_report()
        print("All positions closed. Safe to exit.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NSE index options paper-trading system")
    parser.add_argument("mode", choices=["backtest", "paper", "status"], help="What to run")
    parser.add_argument(
        "--timeframe", default=None,
        help=(
            "Which timeframe to use: a number in minutes (1,3,5,15,30,60), "
            "or 'all' to run every configured timeframe together. "
            "If omitted, uses the default (5m for paper; config.BACKTEST_TIMEFRAMES_MIN for backtest)."
        ),
    )
    parser.add_argument(
        "--index", default=None,
        help=(
            "Which instrument to trade: NIFTY, BANKNIFTY, or FINNIFTY, "
            "or 'all' to run every configured instrument together. "
            "If omitted, runs all instruments (same as 'all')."
        ),
    )
    parser.add_argument(
        "--no-telegram", action="store_true",
        help=(
            "Backtest only: skip sending this run's own Telegram summary. Used when this is "
            "one shard of a multi-index matrix run (see .github/workflows/backtest.yml) -- a "
            "separate 'combine' job sends ONE combined summary afterward instead."
        ),
    )
    args = parser.parse_args()

    setup_logging()

    try:
        database.init_db()
        if args.mode == "backtest":
            run_backtest_mode(args.timeframe, args.index, send_telegram=not args.no_telegram)
        elif args.mode == "paper":
            run_paper_trading_mode(args.timeframe, args.index)
        elif args.mode == "status":
            print_first_run_status()
    except KeyboardInterrupt:
        raise
    except Exception as _crash:
        # Any unexpected crash: print the full traceback (shows in the GitHub
        # Actions log) AND send the tail of it to Telegram, so the real cause
        # reaches you without digging through GitHub logs. Then exit non-zero
        # so the run still shows as failed.
        import traceback as _tb
        full = _tb.format_exc()
        print(full)
        try:
            tail = full[-1500:]
            telegram.send_alert(f"BOT CRASHED ({args.mode} mode)\n"
                                f"{type(_crash).__name__}: {str(_crash)[:300]}\n\n{tail}")
        except Exception as _e:
            print(f"(could not send crash alert to Telegram: {_e})")
        raise SystemExit(1)
