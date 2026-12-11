"""Fetch per-day MT5 market inputs for strategy v1 signal replay."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")
DEFAULT_START = date(2026, 7, 29)
DEFAULT_END = date(2026, 8, 28)
DEFAULT_ZONES = Path("data/strategy-v1/replay-july29/ranges.csv")
DEFAULT_WARMUP_M5_CANDLES = 27


def session_window_utc(day: date) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Return the half-open London 08:00 to New York 17:00 window in UTC."""
    start = datetime.combine(day, time(8), LONDON).astimezone(UTC)
    end = datetime.combine(day, time(17), NEW_YORK).astimezone(UTC)
    return pd.Timestamp(start), pd.Timestamp(end)


def mark_trade_window(ticks: pd.DataFrame, day: date) -> pd.DataFrame:
    """Copy a full-day tick frame and mark ticks inside the local session window."""
    result = ticks.copy()
    start, end = session_window_utc(day)
    times = result.index.get_level_values("precise_time")
    result["in_trade_window"] = (times >= start) & (times < end)
    result["trade_window_start_utc"] = start
    result["trade_window_end_utc"] = end
    return result


def split_m5_warmup(
    candles: pd.DataFrame,
    day: date,
    warmup_count: int,
) -> pd.DataFrame:
    """Keep the day's full M5 bars and the latest completed prior bars."""
    if warmup_count < 0:
        raise ValueError("warmup_count must be non-negative")
    opens = candles.index.get_level_values("date")
    day_start = pd.Timestamp(datetime.combine(day, time.min, UTC))
    day_end = day_start + pd.Timedelta(days=1)
    prior = candles.loc[(opens + pd.Timedelta(minutes=5) <= day_start) & (opens < day_start)].sort_index()
    current = candles.loc[(opens >= day_start) & (opens < day_end)].sort_index()
    if len(prior) < warmup_count:
        raise ValueError(f"Need {warmup_count} completed M5 warm-up candles before {day}; got {len(prior)}")
    warmup = prior.iloc[-warmup_count:] if warmup_count else prior.iloc[:0]
    return pd.concat([warmup, current]).sort_index()


def report_written(path: Path, written_outputs: list[Path]) -> None:
    resolved = path.resolve()
    written_outputs.append(resolved)
    print(f"WROTE {resolved}", flush=True)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", type=date.fromisoformat, default=DEFAULT_START)
    parser.add_argument("--end-date", type=date.fromisoformat, default=DEFAULT_END)
    parser.add_argument("--zones", type=Path, default=DEFAULT_ZONES)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--warmup-m5-candles", type=int, default=DEFAULT_WARMUP_M5_CANDLES)
    parser.add_argument("--symbol", default=None)
    parser.add_argument("--broker", default=None)
    return parser.parse_args()


async def _fetch(args: argparse.Namespace) -> None:
    import MetaTrader5 as mt5

    from config import app_config
    from infrastructure.mt5.init import initialize
    from infrastructure.strategy_v1.mt5_market_data import Mt5MarketDataAdapter
    from infrastructure.strategy_v1.zone_source import CsvZoneSource

    data_root = Path(app_config.path_of_data).resolve()
    if args.zones.is_absolute():
        zones_path = args.zones.resolve()
    else:
        zones_path = args.zones.resolve()
        if not zones_path.is_file():
            zones_path = (data_root / args.zones).resolve()
    if not zones_path.is_relative_to(data_root):
        raise ValueError(f"Zones file must be under DLF_DATA_ROOT ({data_root}): {zones_path}")
    if not zones_path.is_file():
        raise FileNotFoundError(zones_path)
    if args.end_date < args.start_date:
        raise ValueError("--end-date must be on or after --start-date")
    if args.warmup_m5_candles < 0:
        raise ValueError("--warmup-m5-candles must be non-negative")

    zones = CsvZoneSource().load_zones(zones_path)
    zone_dates = zones.index.get_level_values("date").normalize().unique()
    active_days = [item.date() for item in zone_dates if args.start_date <= item.date() <= args.end_date]
    if not active_days:
        raise ValueError("No enabled zone dates fall inside the requested date range")

    symbol = args.symbol or app_config.default_symbol
    broker = args.broker or app_config.default_broker
    output_root = args.output or (
        data_root / "strategy-v1" / f"signal-inputs-{args.start_date:%Y%m%d}-{args.end_date:%Y%m%d}"
    )
    output_root = (data_root / output_root).resolve() if not output_root.is_absolute() else output_root.resolve()
    if not output_root.is_relative_to(data_root):
        raise ValueError(f"Output directory must be under DLF_DATA_ROOT ({data_root}): {output_root}")
    output_root.mkdir(parents=True, exist_ok=True)
    written_outputs: list[Path] = []

    copied_zones = output_root / "zones.csv"
    if zones_path != copied_zones:
        shutil.copy2(zones_path, copied_zones)
        report_written(copied_zones, written_outputs)

    await initialize()
    if not await asyncio.to_thread(mt5.symbol_select, symbol, True):
        code, message = mt5.last_error()
        raise RuntimeError(f"Could not select MT5 symbol {symbol} ({code}: {message})")
    adapter = Mt5MarketDataAdapter()
    try:
        for day in active_days:
            day_start = datetime.combine(day, time.min, UTC)
            day_end = day_start + timedelta(days=1)
            day_dir = output_root / "daily" / day.isoformat()
            day_dir.mkdir(parents=True, exist_ok=True)
            tick_frame = await adapter.get_ticks(symbol, day_start, day_end - timedelta(microseconds=1))
            full_ticks = mark_trade_window(tick_frame, day)
            trading_ticks = full_ticks.loc[full_ticks["in_trade_window"].to_numpy()]

            candle_start = day_start - timedelta(days=10)
            m5_all = await adapter.get_candles(symbol, candle_start, day_end, "5min")
            m15 = await adapter.get_candles(symbol, day_start, day_end, "15min")
            m5 = split_m5_warmup(m5_all, day, args.warmup_m5_candles)
            m15_opens = m15.index.get_level_values("date")
            m15 = m15.loc[(m15_opens >= pd.Timestamp(day_start)) & (m15_opens < pd.Timestamp(day_end))].sort_index()

            output_files = (
                (day_dir / "ticks_full_day.parquet", full_ticks),
                (day_dir / "ticks.parquet", trading_ticks),
                (day_dir / "m5.parquet", m5),
                (day_dir / "m15.parquet", m15),
            )
            for output_path, frame in output_files:
                frame.to_parquet(output_path, compression="zstd")
                report_written(output_path, written_outputs)

            window_start, window_end = session_window_utc(day)
            snapshot = {
                "as_of": (pd.Timestamp(day_end) - pd.Timedelta(nanoseconds=1)).isoformat(),
                "startup_at": pd.Timestamp(day_start).isoformat(),
                "broker": broker,
                "symbol": symbol,
                "ticks": "ticks.parquet",
                "candles_m5": "m5.parquet",
                "candles_m15": "m15.parquet",
                "zones": "../../zones.csv",
            }
            snapshot_path = day_dir / "snapshot.json"
            snapshot_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
            report_written(snapshot_path, written_outputs)
            print(
                f"{day}: ticks={len(trading_ticks)} in-window/{len(full_ticks)} full-day, "
                f"M5={len(m5)} ({args.warmup_m5_candles} warm-up), M15={len(m15)}, "
                f"window=[{window_start.isoformat()},{window_end.isoformat()}) UTC"
            )
        print("OUTPUT FILES", flush=True)
        for output_path in written_outputs:
            print(output_path, flush=True)
    finally:
        await asyncio.to_thread(mt5.shutdown)


def main() -> None:
    from config import app_config  # noqa: F401 - load validated environment settings first

    asyncio.run(_fetch(_arguments()))


if __name__ == "__main__":
    main()
