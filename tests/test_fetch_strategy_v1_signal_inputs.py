from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from domain.schemas.tick import Tick
from scripts.fetch_strategy_v1_signal_inputs import (
    mark_trade_window,
    report_written,
    session_window_utc,
    split_m5_warmup,
)


@pytest.mark.parametrize(
    ("day", "start", "end"),
    [
        (date(2026, 1, 15), "2026-01-15T08:00:00Z", "2026-01-15T22:00:00Z"),
        (date(2026, 7, 29), "2026-07-29T07:00:00Z", "2026-07-29T21:00:00Z"),
        (date(2026, 3, 23), "2026-03-23T08:00:00Z", "2026-03-23T21:00:00Z"),
    ],
)
def test_session_window_converts_local_hours_to_half_open_utc(day: date, start: str, end: str) -> None:
    actual_start, actual_end = session_window_utc(day)

    assert actual_start == pd.Timestamp(start)
    assert actual_end == pd.Timestamp(end)


def test_mark_trade_window_includes_start_excludes_end_and_keeps_all_ticks() -> None:
    times = pd.to_datetime(
        [
            "2026-07-29T06:59:59.999999Z",
            "2026-07-29T07:00:00Z",
            "2026-07-29T20:59:59.999999Z",
            "2026-07-29T21:00:00Z",
        ],
        utc=True,
        format="ISO8601",
    ).astype("datetime64[ns, UTC]")
    index = pd.MultiIndex.from_arrays(
        [["XAUUSD!"] * 4, ["opofinance"] * 4, times.floor("s"), times],
        names=["symbol", "broker", "date", "precise_time"],
    )
    ticks = pd.DataFrame(
        {
            "bid": [1.0, 2.0, 3.0, 4.0],
            "ask": [1.1, 2.1, 3.1, 4.1],
            "last": [0.0] * 4,
            "volume": pd.Series([0] * 4, index=index, dtype="uint64"),
            "flags": pd.Series([0] * 4, index=index, dtype="uint32"),
            "volume_real": [0.0] * 4,
        },
        index=index,
    )

    marked = mark_trade_window(ticks, date(2026, 7, 29))

    assert marked["in_trade_window"].tolist() == [False, True, True, False]
    assert marked["trade_window_start_utc"].eq(pd.Timestamp("2026-07-29T07:00:00Z")).all()
    assert marked["trade_window_end_utc"].eq(pd.Timestamp("2026-07-29T21:00:00Z")).all()
    assert len(marked) == len(ticks)
    assert "in_trade_window" in Tick.validate(marked).columns


def test_split_m5_warmup_uses_latest_completed_bars_and_preserves_full_day() -> None:
    opens = pd.date_range("2026-07-28T23:40:00Z", "2026-07-30T00:00:00Z", freq="5min", inclusive="left")
    index = pd.MultiIndex.from_arrays([["5min"] * len(opens), opens], names=["timeframe", "date"])
    candles = pd.DataFrame({"close": range(len(opens))}, index=index)

    selected = split_m5_warmup(candles, date(2026, 7, 29), warmup_count=3)
    selected_opens = selected.index.get_level_values("date")
    target_start = pd.Timestamp("2026-07-29T00:00:00Z")
    target_end = target_start + pd.Timedelta(days=1)

    assert (
        selected_opens[:3].tolist()
        == pd.to_datetime(["2026-07-28T23:45:00Z", "2026-07-28T23:50:00Z", "2026-07-28T23:55:00Z"], utc=True).tolist()
    )
    assert (selected_opens[3:] >= target_start).all()
    assert (selected_opens[3:] < target_end).all()
    assert len(selected_opens[3:]) == 288


def test_split_m5_warmup_fails_when_history_is_insufficient() -> None:
    opens = pd.date_range("2026-07-29T00:00:00Z", periods=2, freq="5min", tz="UTC")
    index = pd.MultiIndex.from_arrays([["5min"] * 2, opens], names=["timeframe", "date"])

    with pytest.raises(ValueError, match="Need 1 completed M5 warm-up candles"):
        split_m5_warmup(pd.DataFrame({"close": [1.0, 2.0]}, index=index), date(2026, 7, 29), 1)


def test_report_written_prints_and_records_the_resolved_output_path(tmp_path, capsys) -> None:
    output = tmp_path / "ticks.parquet"
    written: list[Path] = []

    report_written(output, written)

    assert written == [output.resolve()]
    assert capsys.readouterr().out == f"WROTE {output.resolve()}\n"
