import json
from pathlib import Path

import pandas as pd
import pytest

from domain.schemas.xau_usd.strategy_v1 import StrategyExecutionEvents
from presentation.cli import strategy_v1


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.parametrize(("with_risk", "reference_matches"), [(True, True), (True, False), (False, True)])
def test_replay_writes_chained_manifests(
    tmp_path: Path,
    monkeypatch,
    capsys,
    with_risk: bool,
    reference_matches: bool,
) -> None:
    monkeypatch.setattr(strategy_v1, "app_config", type("Config", (), {"path_of_data": tmp_path})())
    times = pd.to_datetime(
        ["2026-07-29T09:54:00Z", "2026-07-29T09:55:00Z", "2026-07-29T10:00:00Z", "2026-07-29T10:25:00Z"],
        utc=True,
    ).astype("datetime64[ns, UTC]")
    tick_index = pd.MultiIndex.from_arrays(
        [["XAUUSD!"] * 4, ["opofinance"] * 4, times.floor("s"), times],
        names=["symbol", "broker", "date", "precise_time"],
    )
    pd.DataFrame(
        {
            "bid": [2998.9, 3000.9, 3003.9, 3001.9],
            "ask": [2999.0, 3001.0, 3004.0, 3002.0],
            "last": 0.0,
            "volume": pd.Series(0, index=tick_index, dtype="uint64"),
            "flags": pd.Series(0, index=tick_index, dtype="uint32"),
            "volume_real": 0.0,
        },
        index=tick_index,
    ).to_parquet(tmp_path / "ticks.parquet")
    for minutes, date, periods in [(5, "2026-07-29T04:00:00Z", 78), (15, "2026-07-29T09:00:00Z", 6)]:
        timeframe = f"{minutes}min"
        opens = pd.date_range(date, periods=periods, freq=timeframe).astype("datetime64[ns, UTC]")
        index = pd.MultiIndex.from_arrays([[timeframe] * periods, opens], names=["timeframe", "date"])
        prices = pd.Series(range(periods), index=index, dtype="float64")
        prices = 3100 - prices if minutes == 5 else 2998 + prices * 2
        pd.DataFrame(
            {
                "open": prices,
                "close": prices,
                "high": prices + 1,
                "low": prices - 1,
                "tick_volume": pd.Series(1, index=index, dtype="uint64"),
                "spread": pd.Series(1, index=index, dtype="int32"),
            },
            index=index,
        ).to_parquet(tmp_path / f"m{minutes}.parquet")
    (tmp_path / "ranges.csv").write_text("date,lower,upper,priority,enabled\n2026.07.29,3000,3002,normal,true\n")
    index = pd.DatetimeIndex([pd.Timestamp("2026-07-29T23:00:00Z")], name="date").astype("datetime64[ns, UTC]")
    pd.DataFrame({"session_id": ["recorded-session"], "broker_open": [True]}, index=index).to_parquet(
        tmp_path / "calendar.parquet",
    )
    descriptor = {
        "as_of": times[-1].isoformat(),
        "startup_at": "2026-07-29T09:00:00Z",
        "broker": "opofinance",
        "symbol": "XAUUSD!",
        "ticks": "ticks.parquet",
        "candles_m5": "m5.parquet",
        "candles_m15": "m15.parquet",
        "zones": "ranges.csv",
        "broker_calendar": "calendar.parquet",
    }
    risk_index = pd.DatetimeIndex(times[-1:], name="date")
    pd.DataFrame(
        {
            "symbol": "XAUUSD!",
            "broker": "opofinance",
            "currency": "USD",
            "equity_usd": 400.0,
            "free_margin_usd": 300.0,
            "loss_per_price_dollar_per_lot": 100.0,
            "estimated_cost_per_lot_usd": 20.0,
            "margin_per_lot_usd": 1000.0,
            "volume_min_lots": 0.01,
            "volume_max_lots": 1.0,
            "volume_step_lots": 0.01,
            "minimum_protection_distance": 0.1,
        },
        index=risk_index,
    ).to_parquet(tmp_path / "risk.parquet")
    history = pd.DataFrame(
        {"net_pnl_usd": pd.Series(dtype="float64")},
        index=pd.DatetimeIndex([], name="date", tz="UTC").astype("datetime64[ns, UTC]"),
    )
    history.to_parquet(tmp_path / "history.parquet")
    if with_risk:
        descriptor.update(account_and_costs="risk.parquet", realized_history="history.parquet")
    path = tmp_path / "replay.json"
    path.write_text(json.dumps(descriptor))
    events = [
        {
            "kind": "limit_submitted",
            "direction": "buy",
            "entry_reference": 3002.0,
            "stop_loss": 3002.0 - strategy_v1.StrategyV1Config().sl_distance_usd_outside_session_overlap,
            "take_profit": 3002.0 + 5 * strategy_v1.StrategyV1Config().sl_distance_usd_outside_session_overlap,
        },
        {"kind": "filled", "position_id": "position", "fill_price": 3002.0, "volume_lots": 0.01},
        {
            "kind": "closed",
            "position_id": "position",
            "profit_before_charges_usd": 4.0,
            "commission_cost_usd": 0.2,
            "swap_pnl_usd": 0.0,
            "fee_cost_usd": 0.1,
            "spread_slippage_cost_usd": 0.2,
        },
    ]
    inputs = [str(path)]
    for sequence, event in enumerate(events if with_risk else (), start=1):
        timestamp = times[-1] + pd.Timedelta(seconds=sequence)
        event_index = pd.DatetimeIndex([timestamp], name="date")
        fields = dict.fromkeys(StrategyExecutionEvents.to_schema().columns)
        fields.update(order_id="order", event_id=f"event-{sequence}", **event)
        event_path = tmp_path / f"event-{sequence}.parquet"
        event_frame = pd.DataFrame([fields], index=event_index)
        event_frame.to_parquet(event_path)
        reference_path = tmp_path / f"reference-{sequence}.parquet"
        reference_frame = event_frame.copy()
        if not reference_matches and sequence == 3:
            reference_frame.loc[:, "fee_cost_usd"] = 0.25
        reference_frame.to_parquet(reference_path)
        next_descriptor = dict(
            descriptor,
            as_of=timestamp.isoformat(),
            execution_events=event_path.name,
            reference_execution_events=reference_path.name,
        )
        next_descriptor.pop("realized_history")
        next_path = tmp_path / f"replay-{sequence}.json"
        next_path.write_text(json.dumps(next_descriptor))
        inputs.append(str(next_path))
    assert strategy_v1.main(["replay", *inputs]) == 0
    report = capsys.readouterr().out
    assert '"signals": 1' in report
    summary = json.loads(report[report.rfind("{") :])
    assert summary["order_intents"] == int(with_risk)
    assert summary["realized_trades"] == int(with_risk)
    assert summary["net_pnl_usd"] == pytest.approx(3.5 if with_risk else 0.0)
    provenance_path = Path(summary["provenance"])
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    expected_comparison_status = "not_provided" if not with_risk else "mismatch" if not reference_matches else "partial"
    assert provenance["reference_trace_comparison"]["status"] == expected_comparison_status
    assert len(provenance["snapshots"]) == 1 + (3 if with_risk else 0)
    first_snapshot = provenance["snapshots"][0]
    assert first_snapshot["as_of"] == times[-1].isoformat()
    assert first_snapshot["decision_artifacts"]["signals"]["sha256"]
    assert first_snapshot["execution_artifacts"]["events"]["row_count"] == 0
    assert first_snapshot["execution_artifacts"]["event_records"] == []
    assert provenance["reference_trace_comparison"]["snapshots"][0]["status"] == "not_provided"
    assert first_snapshot["cost_and_execution_assumptions"]["execution_events_mode"] == "unspecified"
    store = strategy_v1.StageManifestStore(tmp_path / "strategy-v1")
    signals, _ = store.latest("signal_generation")
    orders, order = store.latest("order_generation")
    _, position = store.latest("position_management")
    assert order.previous_manifest == signals
    assert position.previous_manifest == orders
    if not with_risk:
        risk_audit = next(file for file in order.generated_files if file.name == "risk_audit")
        assert pd.read_parquet(risk_audit.artifact.path)["reason"].tolist() == ["missing_or_stale_risk_snapshot"]
    else:
        first_event = provenance["snapshots"][1]["execution_artifacts"]["event_records"][0]
        assert first_event["kind"] == "limit_submitted"
        assert pd.Timestamp(first_event["date"]) == times[-1] + pd.Timedelta(seconds=1)
        event_comparisons = provenance["reference_trace_comparison"]["snapshots"][1:]
        event_expected_status = "matched" if reference_matches else "mismatch"
        assert [item["status"] for item in event_comparisons] == [
            "matched",
            "matched",
            event_expected_status,
        ]
        if not reference_matches:
            assert event_comparisons[-1]["differences"] == [{"row": 0, "fields": ["fee_cost_usd"]}]
