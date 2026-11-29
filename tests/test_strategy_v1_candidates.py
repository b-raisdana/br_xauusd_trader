from pathlib import Path

import pandas as pd
import pytest

from domain.xau_usd.strategy_v1 import candidates
from domain.xau_usd.strategy_v1.config import StrategyV1Config
from infrastructure.strategy_v1.zone_source import CsvZoneSource


@pytest.mark.parametrize(("minute", "expected"), [(25, True), (30, False)])
def test_pullback_uses_exclusive_return_deadline(tmp_path: Path, minute: int, expected: bool) -> None:
    source = tmp_path / "zones.csv"
    source.write_text("date,lower,upper,priority,enabled\n2026.07.29,3000,3002,normal,true\n")
    zones = CsvZoneSource().load_zones(source)
    times = pd.to_datetime(
        ["2026-07-29T09:54:00Z", "2026-07-29T09:55:00Z", "2026-07-29T10:00:00Z", f"2026-07-29T10:{minute}:00Z"],
        utc=True,
    ).astype("datetime64[ns, UTC]")
    rows = pd.DataFrame({"time": times, "ask": [2999.0, 3001.0, 3004.0, 3002.0], "trend": [1, 1, 1, 1]})
    close_times = pd.date_range("2026-07-29T09:55:00Z", periods=8, freq="5min").astype("datetime64[ns, UTC]")
    indicators = pd.DataFrame({"rsi_buy_ready": True, "macd_buy_confirmed": False}, index=close_times)
    close = pd.Series([3003.01], index=times[2:3], name="close")
    _, pullbacks = candidates._direction_candidates(
        rows,
        zones,
        zones.droplevel("date"),
        indicators,
        indicators["rsi_buy_ready"] * 3001.0,
        close,
        StrategyV1Config(),
        buy=True,
    )
    assert (not pullbacks.empty) == expected


def test_nested_zones_preserve_unique_outer_membership(tmp_path: Path) -> None:
    source = tmp_path / "zones.csv"
    source.write_text(
        "date,lower,upper,priority,enabled\n2026.07.29,3000,3006,normal,true\n2026.07.29,3001,3002,normal,true\n",
    )
    zones = CsvZoneSource().load_zones(source)
    result = candidates.unique_zone_membership(pd.Series([3001.5, 3003.0]), zones)
    assert pd.isna(result.iloc[0])
    assert result.iloc[1] == "zone-0000"


def test_same_timestamp_signals_keep_source_tick_order() -> None:
    time = pd.Timestamp("2026-07-29T10:05Z")
    first = pd.DataFrame(
        {
            "confirmation_time": [time],
            "tick_row": [4],
            "entry_reference": [3001.1],
            "zone_id": ["a"],
            "setup_id": ["first"],
            "expires_at": pd.DatetimeIndex([time + pd.Timedelta(minutes=10)]).as_unit("ns"),
        }
    )
    second = first.assign(tick_row=5, entry_reference=3001.2, setup_id="second")
    result = candidates._combine_results(second, first)
    assert result["entry_reference"].tolist() == [3001.1, 3001.2]
    assert result["direction"].tolist() == ["sell", "buy"]


def test_daily_candidates_do_not_use_yesterdays_trend_before_first_candle(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "zones.csv"
    source.write_text("date,lower,upper,priority,enabled\n2026.07.29,3000,3002,normal,true\n")
    zones = CsvZoneSource().load_zones(source)
    times = pd.date_range("2026-07-29T00:01Z", periods=2, freq="1min").astype("datetime64[ns, UTC]")
    tick_index = pd.MultiIndex.from_arrays(
        [["XAUUSD!"] * 2, ["opofinance"] * 2, times, times],
        names=["symbol", "broker", "date", "precise_time"],
    )
    ticks = pd.DataFrame(
        {
            "bid": [3003.9, 3000.9],
            "ask": [3004.0, 3001.0],
            "last": 0.0,
            "volume_real": 0.0,
            "volume": pd.Series(0, index=tick_index, dtype="uint64"),
            "flags": pd.Series(0, index=tick_index, dtype="uint32"),
        },
        index=tick_index,
    )

    def bars(timeframe: str) -> pd.DataFrame:
        opens = pd.date_range("2026-07-28T23:00Z", periods=5, freq=timeframe).astype("datetime64[ns, UTC]")
        index = pd.MultiIndex.from_arrays([[timeframe] * len(opens), opens], names=["timeframe", "date"])
        close = pd.Series([3010.0, 3008.0, 3006.0, 3004.0, 3002.0], index=index)
        return pd.DataFrame(
            {
                "open": close,
                "close": close,
                "high": close + 1.0,
                "low": close - 1.0,
                "tick_volume": pd.Series(1, index=index, dtype="uint64"),
                "spread": pd.Series(1, index=index, dtype="int32"),
            },
            index=index,
        )

    monkeypatch.setattr(
        candidates,
        "indicator_confirmations",
        lambda close, config: pd.DataFrame(
            {"rsi_buy_ready": True, "macd_buy_confirmed": True, "rsi_sell_ready": False, "macd_sell_confirmed": False},
            index=close.index,
        ),
    )
    result = candidates.daily_signal_candidates(
        ticks, bars("5min"), bars("15min"), zones, times[0], times[-1], StrategyV1Config()
    )
    assert result.empty
