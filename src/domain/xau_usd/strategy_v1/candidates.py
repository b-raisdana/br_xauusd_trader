from datetime import datetime

import pandas as pd
from pandera import typing as pt

from br_pre_commit import pandera_validate
from domain.schemas.common.ohlcv import MultiTimeframeTicksSpreadOHLC
from domain.schemas.tick import Tick
from domain.schemas.xau_usd.strategy_v1 import SignalCandidateRows
from domain.schemas.xau_usd.zones import StrategyZoneRows

from ._time_index import utc_times
from .config import StrategyV1Config
from .reversals import _combine_results, _empty_signals, _zone_exit_rows
from .signals import indicator_confirmations
from .trend import m15_trend
from .zones import unique_zone_membership


@pandera_validate
def daily_signal_candidates(
    ticks: pt.DataFrame[Tick],
    m5: pt.DataFrame[MultiTimeframeTicksSpreadOHLC],
    m15: pt.DataFrame[MultiTimeframeTicksSpreadOHLC],
    zones: pt.DataFrame[StrategyZoneRows],
    startup: datetime,
    as_of: datetime,
    config: StrategyV1Config,
) -> pt.DataFrame[SignalCandidateRows]:
    if zones.empty or ticks.empty:
        return _empty_signals()
    times = ticks.index.get_level_values("precise_time")
    if not times.is_monotonic_increasing:
        raise ValueError("Tick timestamps must be ordered")
    if m5.empty or m15.empty:
        raise ValueError("Signal generation requires M5 and M15 history")
    day = zones.index.get_level_values("date")
    if day.nunique() != 1:
        raise ValueError("Select one UTC zone day")
    zone_ids = zones.index.get_level_values("zone_id")
    if not zone_ids.is_unique:
        raise ValueError("Zone IDs must be unique within a UTC day")
    selected = ticks.loc[(times >= startup) & (times <= as_of) & (times.floor("D") == day[0])]
    if selected.empty:
        return _empty_signals()

    minute5 = pd.Timedelta(minutes=config.m5_timeframe_minutes)
    minute15 = pd.Timedelta(minutes=config.m15_timeframe_minutes)
    close_m5 = m5["close"].set_axis(utc_times(m5.index))
    indicators = indicator_confirmations(close_m5, config)
    indicators.index = utc_times(indicators.index) + minute5
    trend = m15_trend(m15[["high", "low"]].set_axis(utc_times(m15.index)), config)
    opens_m15 = utc_times(trend.index)
    close_m15 = pd.Series(m15["close"].array, index=opens_m15 + minute15, name="close")
    current_day = opens_m15.normalize() == day[0]
    day_trend = trend["trend"].loc[current_day].set_axis(close_m15.index[current_day])
    tick_times = selected.index.get_level_values("precise_time")
    rows = pd.DataFrame(
        {
            "time": tick_times,
            "bid": selected["bid"].array,
            "ask": selected["ask"].array,
            "trend": day_trend.reindex(tick_times, method="ffill").fillna(0).array,
        },
    )
    bounds = zones.droplevel("date")
    buys = _direction_candidates(rows, zones, bounds, indicators, close_m5, close_m15, config, buy=True)
    sells = _direction_candidates(rows, zones, bounds, indicators, close_m5, close_m15, config, buy=False)
    return _combine_results(buys[0], sells[0], buys[1], sells[1])


@pandera_validate(allow_pandas_dataframe=True)
def _direction_candidates(
    rows: pd.DataFrame,
    zones: pt.DataFrame[StrategyZoneRows],
    bounds: pd.DataFrame,
    indicators: pd.DataFrame,
    close_m5: pd.Series,
    close_m15: pd.Series,
    config: StrategyV1Config,
    *,
    buy: bool,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    direction = "buy" if buy else "sell"
    price = rows["ask" if buy else "bid"]
    membership = unique_zone_membership(price, zones).astype("string")
    visit = membership.fillna("").ne(membership.shift().fillna("")).astype("int64").cumsum()
    edge = membership.map(bounds["upper" if buy else "lower"])
    prior = price.shift()
    entered = membership.notna() & (prior.gt(edge) if buy else prior.lt(edge))
    trend = rows["trend"]
    favorable = trend.eq(1 if buy else -1)
    opposite = trend.eq(-1 if buy else 1)
    time = rows["time"]
    flags = indicators.reindex(pd.DatetimeIndex(time), method="ffill").fillna(False)
    flags.index = rows.index
    rsi = flags[f"rsi_{direction}_ready"]
    macd = flags[f"macd_{direction}_confirmed"]
    lower = membership.map(bounds["lower"])
    upper = membership.map(bounds["upper"])
    fresh_touch = (prior.lt(lower) | prior.gt(upper)) & trend.ne(0)
    armed_visit = fresh_touch.fillna(False).groupby(visit).transform("first")
    previous_inside = membership.where(armed_visit)
    # A visit can trigger one breakout. A fresh visit is required to arm another.
    touches = pd.DataFrame({"time": time, "zone_id": previous_inside, "visit": visit}).dropna()
    breaks = (
        close_m15.rename_axis("time")
        .reset_index()
        .merge(
            bounds[[]].reset_index(),
            how="cross",
        )
    )
    breaks["zone_id"] = breaks["zone_id"].astype("string")
    breaks = pd.merge_asof(
        breaks,
        touches,
        on="time",
        by="zone_id",
        allow_exact_matches=False,
    ).dropna()
    break_edge = breaks["zone_id"].map(bounds["upper" if buy else "lower"])
    breakout = (
        breaks["close"].gt(break_edge + config.breakout_buffer_usd)
        if buy
        else breaks["close"].lt(break_edge - config.breakout_buffer_usd)
    )
    breaks = breaks.loc[breakout].drop_duplicates(["zone_id", "visit"]).rename(columns={"time": "break_time"})
    breaks["zone_id"] = breaks["zone_id"].astype("string")
    entries = pd.DataFrame({"time": time, "zone_id": membership, "visit": visit, "aligned": favorable}).loc[entered]
    returns = pd.merge_asof(
        entries,
        breaks[["break_time", "zone_id"]],
        left_on="time",
        right_on="break_time",
        by="zone_id",
    )
    minute5 = pd.Timedelta(minutes=config.m5_timeframe_minutes)
    return_window = minute5 * (config.breakout_return_window_m5 + 1)
    returns = returns.loc[returns["time"].lt(returns["break_time"] + return_window)]
    # Leaving a visit cancels confirmation; reentry cannot restart its confirmation window.
    returns["first_return"] = returns.groupby(["zone_id", "break_time"])["time"].transform("min")
    returns = returns.loc[returns["aligned"]]
    pullback_start = returns.set_index("visit")["first_return"].reindex(visit).set_axis(rows.index)
    first_entry_rsi = rsi.loc[entries.index].set_axis(entries["visit"])
    pullback_immediate = first_entry_rsi.reindex(visit).set_axis(rows.index).eq(True) & time.eq(pullback_start)
    pullbacks = _select(
        rows,
        membership,
        price,
        pullback_start,
        (pullback_immediate | macd),
        direction,
        config,
    )

    starts = time.where(entered & opposite & rsi)
    reversal_start = starts.groupby(membership).ffill()
    invalidations = _zone_exit_rows(
        close_times=indicators.index,
        close_prices=close_m5.reset_index(drop=True),
        zone_bounds=bounds.reset_index()[["zone_id", "lower", "upper"]].astype({"zone_id": "string"}),
        buffer_usd=config.reversal_exit_buffer_usd,
    )
    inside = pd.DataFrame({"time": time, "zone_id": membership}).dropna().reset_index(names="tick_row")
    last_exit = (
        pd.merge_asof(
            inside,
            invalidations,
            left_on="time",
            right_on="invalidation_time",
            by="zone_id",
        )
        .set_index("tick_row")["invalidation_time"]
        .reindex(rows.index)
    )
    reversals = _select(
        rows,
        membership,
        price,
        reversal_start,
        macd & ~last_exit.gt(reversal_start),
        direction,
        config,
    )
    return reversals, pullbacks


@pandera_validate(allow_pandas_dataframe=True)
def _select(
    rows: pd.DataFrame,
    membership: pd.Series,
    price: pd.Series,
    start: pd.Series,
    confirmed: pd.Series,
    direction: str,
    config: StrategyV1Config,
) -> pd.DataFrame:
    candle = pd.Timedelta(minutes=config.m5_timeframe_minutes)
    day_end = rows["time"].dt.normalize() + pd.Timedelta(days=1)
    expires = start.dt.floor(candle) + candle * config.confirmation_window_m5
    expires = expires.where(expires.lt(day_end), day_end)
    eligible = start.notna() & rows["time"].lt(expires) & confirmed
    result = pd.DataFrame(
        {
            "confirmation_time": rows["time"],
            "tick_row": rows.index,
            "zone_id": membership,
            "entry_reference": price,
            "setup_id": start.astype("string") + "|" + membership + "|" + direction,
            "expires_at": expires,
        },
    )
    return result.loc[eligible].drop_duplicates("setup_id")
