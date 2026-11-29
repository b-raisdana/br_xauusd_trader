from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from application.contracts.strategy_v1_position import position_state_frame
from application.use_cases.strategy_v1.contracts import (
    ArtifactReference,
    LimitIntent,
    OrderResult,
    SignalResult,
    StrategySnapshot,
)
from application.use_cases.strategy_v1.ingress import StrategySnapshotIngress
from application.use_cases.strategy_v1.position_service import PositionStageService
from application.use_cases.strategy_v1.stages import OrderStageService
from domain.xau_usd.strategy_v1 import PositionState, PositionStatus
from infrastructure.strategy_v1.zone_source import CsvZoneSource


class _MemoryArtifactStore:
    def __init__(self, frames: dict[Path, pd.DataFrame]) -> None:
        self.frames = frames
        self.sequence = 0

    def read_frame(self, reference: ArtifactReference) -> pd.DataFrame:
        return self.frames[reference.path]

    def write_frame(self, frame: pd.DataFrame, *, schema_id: str) -> ArtifactReference:
        self.sequence += 1
        path = Path(f"memory-{self.sequence}")
        self.frames[path] = frame.copy()
        return ArtifactReference(
            path=path,
            sha256="0" * 64,
            schema_id=schema_id,
            row_count=len(frame),
            index_names=tuple(frame.index.names),
            columns=tuple(frame.columns),
        )


def _reference(name: str, frame: pd.DataFrame | None = None) -> ArtifactReference:
    return ArtifactReference(
        path=Path(name),
        sha256="0" * 64,
        schema_id="test",
        row_count=0 if frame is None else len(frame),
        index_names=("date",),
        columns=() if frame is None else tuple(frame.columns),
    )


def _execution_events(event: dict[str, str | float | datetime | None] | None = None) -> pd.DataFrame:
    columns: dict[str, list[str | float | datetime | None]] = {
        "event_id": [] if event is None else [event["event_id"]],
        "kind": [] if event is None else [event["kind"]],
        "order_id": [] if event is None else [event["order_id"]],
        "position_id": [] if event is None else [event.get("position_id")],
        "direction": [] if event is None else [event.get("direction")],
        "entry_reference": [] if event is None else [event.get("entry_reference")],
        "fill_price": [] if event is None else [event.get("fill_price")],
        "volume_lots": [] if event is None else [event.get("volume_lots")],
        "stop_loss": [] if event is None else [event.get("stop_loss")],
        "take_profit": [] if event is None else [event.get("take_profit")],
        "close_reason": [] if event is None else [event.get("close_reason")],
        "profit_before_charges_usd": [] if event is None else [event.get("profit_before_charges_usd")],
        "commission_cost_usd": [] if event is None else [event.get("commission_cost_usd")],
        "swap_pnl_usd": [] if event is None else [event.get("swap_pnl_usd")],
        "fee_cost_usd": [] if event is None else [event.get("fee_cost_usd")],
        "spread_slippage_cost_usd": [] if event is None else [event.get("spread_slippage_cost_usd")],
    }
    frame = pd.DataFrame(columns)
    for column in (
        "entry_reference",
        "fill_price",
        "volume_lots",
        "stop_loss",
        "take_profit",
        "profit_before_charges_usd",
        "commission_cost_usd",
        "swap_pnl_usd",
        "fee_cost_usd",
        "spread_slippage_cost_usd",
    ):
        frame[column] = frame[column].astype("float64")
    frame.index = pd.DatetimeIndex(
        [] if event is None else [event["event_time"]],
        tz="UTC",
        name="date",
    ).astype("datetime64[ns, UTC]")
    return frame


def _incoming(store: _MemoryArtifactStore, state: PositionState, event: pd.DataFrame, as_of: datetime) -> OrderResult:
    state_frame = position_state_frame(state, as_of)
    calendar = pd.DataFrame(
        {"session_id": ["session-1"], "broker_open": [True]},
        index=pd.DatetimeIndex([datetime(2026, 7, 29, 20, tzinfo=UTC)], name="date").as_unit("ns"),
    )
    state_ref = _reference("state", state_frame)
    event_ref = _reference("events", event)
    calendar_ref = _reference("calendar", calendar)
    generic_ref = _reference("source")
    snapshot = StrategySnapshot(
        snapshot_id="snapshot-1",
        as_of=as_of,
        symbol="XAUUSD!",
        broker="opofinance",
        ticks=generic_ref,
        candles_m5=generic_ref,
        candles_m15=generic_ref,
        zones=generic_ref,
        account_and_costs=generic_ref,
        broker_calendar=calendar_ref,
        execution_events=event_ref,
    )
    store.frames[state_ref.path] = state_frame
    store.frames[event_ref.path] = event
    store.frames[calendar_ref.path] = calendar
    return OrderResult(
        run_id="run-1",
        snapshot=snapshot,
        signal_result=generic_ref,
        orders=generic_ref,
        risk_audit=generic_ref,
        state=state_ref,
    )


def test_position_stage_emits_close_retry_from_fresh_snapshot_without_second_position():
    as_of = datetime(2026, 7, 29, 10, 5, tzinfo=UTC)
    state = PositionState(
        status=PositionStatus.CLOSE_RETRY_REQUIRED,
        order_id="order-1",
        position_id="position-1",
        direction="buy",
        entry_reference=4000.0,
        fill_price=4000.0,
        volume_lots=0.01,
        stop_loss=3994.0,
        take_profit=4030.0,
        opened_at=datetime(2026, 7, 29, 10, tzinfo=UTC),
        close_retry_count=1,
    )
    store = _MemoryArtifactStore({})

    result = PositionStageService(store).execute(_incoming(store, state, _execution_events(), as_of))

    assert store.read_frame(result.positions).iloc[0]["action"] == "retry_close"
    assert store.read_frame(result.state).iloc[0]["status"] == "close_retry_required"
    assert store.read_frame(result.realized_results).empty


def test_position_stage_records_realized_close_and_net_pnl_in_result_artifact():
    as_of = datetime(2026, 7, 29, 10, 5, tzinfo=UTC)
    state = PositionState(
        status=PositionStatus.OPEN,
        order_id="order-1",
        position_id="position-1",
        direction="sell",
        entry_reference=4000.0,
        fill_price=4000.0,
        volume_lots=0.01,
        stop_loss=4006.0,
        take_profit=3970.0,
        opened_at=datetime(2026, 7, 29, 10, tzinfo=UTC),
    )
    event_time = datetime(2026, 7, 29, 10, 4, tzinfo=UTC)
    event = _execution_events(
        {
            "event_id": "close-1",
            "kind": "closed",
            "event_time": event_time,
            "order_id": "order-1",
            "position_id": "position-1",
            "profit_before_charges_usd": 30.0,
            "commission_cost_usd": 6.0,
            "swap_pnl_usd": -2.0,
            "fee_cost_usd": 1.0,
            "spread_slippage_cost_usd": 3.0,
        },
    )
    store = _MemoryArtifactStore({})

    result = PositionStageService(store).execute(_incoming(store, state, event, as_of))

    assert store.read_frame(result.positions).iloc[0]["status"] == "flat"
    assert store.read_frame(result.realized_results)["net_pnl_usd"].iloc[0] == 18.0


def _limit_intent() -> LimitIntent:
    return LimitIntent(
        signal_id="signal-1",
        direction="buy",
        entry_reference=4000.0,
        volume_lots=0.01,
        stop_loss=3994.0,
        take_profit=4030.0,
        expires_at=datetime(2026, 7, 29, 10, 5, tzinfo=UTC),
    )


def test_order_stage_blocks_new_signal_until_expired_limit_is_reconciled() -> None:
    as_of = datetime(2026, 7, 29, 10, 6, tzinfo=UTC)
    store = _MemoryArtifactStore({})
    order = _incoming(store, PositionState(), _execution_events(), as_of)
    signals = pd.DataFrame(
        {
            "signal_id": ["signal-2"],
            "setup_type": ["pullback"],
            "direction": ["buy"],
            "zone_id": ["zone-1"],
            "entry_reference": [4000.0],
            "expires_at": pd.to_datetime(["2026-07-29T10:15Z"]).astype("datetime64[ns, UTC]"),
        },
        index=pd.DatetimeIndex([as_of], name="date").astype("datetime64[ns, UTC]"),
    )
    incoming = SignalResult(
        run_id=order.run_id,
        snapshot=order.snapshot.model_copy(update={"limit_intent": _limit_intent()}),
        signals=store.write_frame(signals, schema_id="test"),
        state=order.state,
        rejections=order.risk_audit,
    )
    result = OrderStageService(store).execute(incoming)
    assert store.read_frame(result.orders).empty
    assert store.read_frame(result.risk_audit).iloc[0]["reason"] == "waiting_for_limit_reconciliation"


@pytest.mark.parametrize("event_kind", ["limit_submitted", "limit_rejected"])
def test_late_limit_resolution_prevents_an_untracked_pending_order(event_kind: str) -> None:
    as_of = datetime(2026, 7, 29, 10, 6, tzinfo=UTC)
    store = _MemoryArtifactStore({})
    intent = _limit_intent()
    event = _execution_events(
        {
            "event_id": "response-1",
            "event_time": as_of,
            "kind": event_kind,
            "order_id": "order-1",
            "direction": intent.direction,
            "entry_reference": intent.entry_reference,
            "stop_loss": intent.stop_loss,
            "take_profit": intent.take_profit,
            "volume_lots": intent.volume_lots,
        },
    )
    event["intent_signal_id"] = intent.signal_id
    order = _incoming(store, PositionState(), event, as_of)
    result = PositionStageService(store).execute(
        order.model_copy(
            update={
                "snapshot": order.snapshot.model_copy(update={"limit_intent": intent}),
            }
        )
    )
    assert result.snapshot.limit_intent is None
    assert result.snapshot.consumed_signal_ids == (intent.signal_id,)
    expected = ("limit_pending", "cancel_limit") if event_kind == "limit_submitted" else ("flat", "none")
    assert tuple(store.read_frame(result.positions).iloc[0][["status", "action"]]) == expected


def test_reversal_order_waits_for_close_confirmation_and_fresh_risk(tmp_path: Path) -> None:
    at = pd.Timestamp("2026-07-29T10:05Z")
    store = _MemoryArtifactStore({})
    open_state = PositionState(
        status=PositionStatus.OPEN,
        order_id="order-1",
        position_id="position-1",
        direction="buy",
        entry_reference=4000.0,
        fill_price=4000.0,
        volume_lots=0.01,
        stop_loss=3994.0,
        take_profit=4030.0,
        opened_at=at - pd.Timedelta(minutes=5),
    )
    orders = OrderStageService(store)
    positions = PositionStageService(store)
    initial = _incoming(store, open_state, _execution_events(), at)
    signals = pd.DataFrame(
        {
            "signal_id": ["same", "reverse"],
            "setup_type": ["pullback", "reversal"],
            "direction": ["buy", "sell"],
            "zone_id": ["zone-0000", "zone-0000"],
            "entry_reference": [4000.0, 4000.0],
            "expires_at": pd.DatetimeIndex([at + pd.Timedelta(minutes=10)] * 2).as_unit("ns"),
        },
        index=pd.DatetimeIndex([at] * 2, name="date").as_unit("ns"),
    )
    signal = SignalResult(
        run_id=initial.run_id,
        snapshot=initial.snapshot,
        state=initial.state,
        signals=store.write_frame(signals, schema_id="test"),
        rejections=initial.risk_audit,
    )
    close_order = orders.execute(signal)
    assert store.read_frame(close_order.orders)[["action", "signal_id"]].iloc[0].tolist() == [
        "request_close",
        "reverse",
    ]
    requested = positions.execute(close_order)
    assert requested.snapshot.reverse_signal_id == "reverse"
    assert store.read_frame(requested.state).iloc[0]["status"] == "open"

    at_close = at + pd.Timedelta(seconds=1)
    closed = _execution_events(
        {
            "event_id": "closed",
            "kind": "closed",
            "event_time": at_close,
            "order_id": "order-1",
            "position_id": "position-1",
            "profit_before_charges_usd": 1.0,
            "commission_cost_usd": 0.1,
            "swap_pnl_usd": 0.0,
            "fee_cost_usd": 0.0,
            "spread_slippage_cost_usd": 0.0,
        },
    )
    history = store.write_frame(
        pd.DataFrame(
            {"net_pnl_usd": pd.Series(dtype="float64")}, index=pd.DatetimeIndex([], name="date", tz="UTC").as_unit("ns")
        ),
        schema_id="test",
    )
    requested = requested.model_copy(
        update={
            "snapshot": requested.snapshot.model_copy(
                update={
                    "realized_history": history,
                }
            )
        }
    )
    ingress = StrategySnapshotIngress()
    event_snapshot = initial.snapshot.model_copy(
        update={
            "as_of": at_close,
            "execution_events": store.write_frame(closed, schema_id="test"),
        }
    )
    after_event = ingress.append_snapshot(requested, event_snapshot)
    event_order = orders.execute(
        signal.model_copy(update={"snapshot": after_event.snapshot, "state": after_event.state})
    )
    assert store.read_frame(event_order.orders).empty
    flattened = positions.execute(event_order)
    assert store.read_frame(flattened.state).iloc[0]["status"] == "flat"

    later = at_close + pd.Timedelta(seconds=1)
    tick_index = pd.MultiIndex.from_arrays([[later]], names=["precise_time"])
    fresh = initial.snapshot.model_copy(
        update={
            "as_of": later,
            "ticks": store.write_frame(
                pd.DataFrame({"bid": [4000.0], "ask": [4000.1]}, index=tick_index), schema_id="test"
            ),
            "account_and_costs": store.write_frame(pd.DataFrame(), schema_id="test"),
        }
    )
    next_cycle = ingress.append_snapshot(flattened, fresh)
    next_order = orders.execute(signal.model_copy(update={"snapshot": next_cycle.snapshot, "state": next_cycle.state}))
    assert store.read_frame(next_order.orders).empty
    assert store.read_frame(next_order.risk_audit)[["reason", "signal_id"]].iloc[0].tolist() == [
        "missing_or_stale_risk_snapshot",
        "reverse",
    ]

    zones_path = tmp_path / "zones.csv"
    zones_path.write_text("date,lower,upper,priority,enabled\n2026.07.29,3999,4001,normal,true\n", encoding="ascii")
    risk = pd.DataFrame(
        {
            "symbol": ["XAUUSD!"],
            "broker": ["opofinance"],
            "currency": ["USD"],
            "equity_usd": [400.0],
            "free_margin_usd": [300.0],
            "loss_per_price_dollar_per_lot": [100.0],
            "estimated_cost_per_lot_usd": [20.0],
            "margin_per_lot_usd": [1000.0],
            "volume_min_lots": [0.01],
            "volume_max_lots": [1.0],
            "volume_step_lots": [0.01],
            "minimum_protection_distance": [0.1],
        },
        index=pd.DatetimeIndex([later], name="date").as_unit("ns"),
    )
    ready = next_cycle.snapshot.model_copy(
        update={
            "zones": store.write_frame(CsvZoneSource().load_zones(zones_path), schema_id="test"),
            "account_and_costs": store.write_frame(risk, schema_id="test"),
        }
    )
    reverse_order = orders.execute(signal.model_copy(update={"snapshot": ready, "state": next_cycle.state}))
    assert store.read_frame(reverse_order.orders).iloc[0][["action", "signal_id", "direction"]].tolist() == [
        "prepare_limit",
        "reverse",
        "sell",
    ]
