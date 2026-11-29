from datetime import datetime

import pandas as pd

from application.contracts.strategy_v1_position import position_state_frame
from application.ports.strategy_v1 import ArtifactStore
from br_pre_commit import pandera_validate
from domain.schemas.xau_usd.strategy_v1 import (
    BrokerCalendarRows,
    PositionSnapshotRows,
    PositionStateRows,
    RealizedTradeRows,
    StrategyExecutionEvents,
)
from domain.xau_usd.strategy_v1 import (
    PositionEvent,
    PositionState,
    PositionStatus,
    PositionTransition,
    apply_position_event,
    position_deadline_action,
    request_close_retry,
)
from domain.xau_usd.strategy_v1.config import StrategyV1Config
from helper.importer import pt

from .contracts import LimitIntent, OrderResult, PositionResult, StrategySnapshot


class PositionStageService:
    def __init__(self, artifact_store: ArtifactStore, config: StrategyV1Config | None = None) -> None:
        self.artifact_store = artifact_store
        self.config = config

    def execute(self, incoming: OrderResult) -> PositionResult:
        prior_state = state_from_frame(self.artifact_store.read_frame(incoming.state))
        snapshot = incoming.snapshot
        config = self.config or snapshot.config
        events = self.artifact_store.read_frame(snapshot.execution_events)
        execution_events = None if events.empty else execution_event_from_frame(events)
        if execution_events is not None and (
            execution_events.event_time > snapshot.as_of
            or (snapshot.previous_as_of is not None and execution_events.event_time <= snapshot.previous_as_of)
        ):
            raise ValueError("Execution event must be within the current snapshot interval")
        intents = (
            self.artifact_store.read_frame(incoming.orders)
            if incoming.orders.row_count and execution_events is None
            else pd.DataFrame()
        )
        actions = intents.get("action", pd.Series(dtype="str"))
        if execution_events is not None:
            transition, snapshot = _apply_execution_event(prior_state, snapshot, execution_events)
        elif prior_state.status == PositionStatus.CLOSE_RETRY_REQUIRED:
            transition = request_close_retry(prior_state)
        elif prior_state.status == PositionStatus.FLAT:
            if actions.eq("prepare_limit").any():
                row = intents.loc[actions.eq("prepare_limit")].iloc[0]
                intent = LimitIntent.model_validate(row.loc[list(LimitIntent.model_fields)].to_dict())
                snapshot = snapshot.model_copy(update={"limit_intent": intent})
            transition = PositionTransition(state=prior_state)
        elif prior_state.status == PositionStatus.OPEN and actions.eq("request_close").any():
            signal_id = str(intents.loc[actions.eq("request_close"), "signal_id"].iloc[0])
            snapshot = snapshot.model_copy(update={"reverse_signal_id": signal_id})
            transition = PositionTransition(state=prior_state, action="request_close")
        elif (
            prior_state.status == PositionStatus.LIMIT_PENDING
            and snapshot.pending_limit_expires_at is not None
            and snapshot.as_of >= snapshot.pending_limit_expires_at
        ):
            transition = PositionTransition(state=prior_state, action="cancel_limit")
        else:
            calendar = broker_calendar(self.artifact_store.read_frame(incoming.snapshot.broker_calendar))
            market_close_at = calendar.index[0].to_pydatetime()
            action = position_deadline_action(
                prior_state,
                incoming.snapshot.as_of,
                market_close_at,
                config,
            )
            transition = PositionTransition(state=prior_state, action=action or "none")

        state_reference = self.artifact_store.write_frame(
            position_state_frame(transition.state, incoming.snapshot.as_of),
            schema_id="strategy-v1.position-state.1",
        )
        positions_reference = self.artifact_store.write_frame(
            position_snapshot_frame(transition, incoming.snapshot.as_of),
            schema_id="strategy-v1.positions.1",
        )
        if transition.realized_net_pnl_usd is not None and transition.realized_net_pnl_usd > -1:
            snapshot = snapshot.model_copy(update={"consecutive_budget_basis_usd": None})
        realized = realized_results_frame(transition, execution_events, snapshot.as_of)
        if snapshot.realized_history is not None and not realized.empty:
            history = self.artifact_store.read_frame(snapshot.realized_history)
            history = pd.concat([history, realized]).sort_index(kind="stable")
            snapshot = snapshot.model_copy(
                update={
                    "realized_history": self.artifact_store.write_frame(
                        history,
                        schema_id="strategy-v1.realized-history.1",
                    )
                }
            )
        realized_reference = self.artifact_store.write_frame(
            realized,
            schema_id="strategy-v1.realized-trades.1",
        )
        return PositionResult(
            run_id=incoming.run_id,
            snapshot=snapshot,
            order_result=incoming.orders,
            positions=positions_reference,
            realized_results=realized_reference,
            state=state_reference,
        )


def _apply_execution_event(
    state: PositionState,
    snapshot: StrategySnapshot,
    event: PositionEvent,
) -> tuple[PositionTransition, StrategySnapshot]:
    transition = apply_position_event(state, event)
    if state.last_event_id == event.event_id:
        return transition, snapshot

    intent = snapshot.limit_intent
    if event.kind == "limit_rejected":
        if intent is None or event.intent_signal_id != intent.signal_id:
            raise ValueError("LIMIT rejection does not match the outstanding intent")
        return transition, _resolve_limit_intent(snapshot, intent)

    if event.kind == "limit_submitted" and intent is not None:
        _check_limit_acknowledgement(intent, event)
        snapshot = _resolve_limit_intent(snapshot, intent).model_copy(
            update={"pending_limit_expires_at": intent.expires_at},
        )
        if snapshot.as_of >= intent.expires_at:
            transition = PositionTransition(state=transition.state, action="cancel_limit")
    elif event.kind in {"limit_canceled", "filled"}:
        snapshot = snapshot.model_copy(update={"pending_limit_expires_at": None})
    return transition, snapshot


def _resolve_limit_intent(snapshot: StrategySnapshot, intent: LimitIntent) -> StrategySnapshot:
    return snapshot.model_copy(
        update={
            "consumed_signal_ids": (*snapshot.consumed_signal_ids, intent.signal_id),
            "limit_intent": None,
            "reverse_signal_id": None,
        },
    )


def _check_limit_acknowledgement(intent: LimitIntent, event: PositionEvent) -> None:
    confirmation = (event.direction, event.entry_reference, event.stop_loss, event.take_profit)
    if confirmation != (intent.direction, intent.entry_reference, intent.stop_loss, intent.take_profit):
        raise ValueError("LIMIT acknowledgement differs from the prepared intent")
    if event.intent_signal_id is not None and event.intent_signal_id != intent.signal_id:
        raise ValueError("LIMIT acknowledgement has the wrong signal ID")
    if event.volume_lots is not None and event.volume_lots != intent.volume_lots:
        raise ValueError("LIMIT acknowledgement has the wrong order volume")


@pandera_validate
def state_from_frame(frame: pt.DataFrame[PositionStateRows]) -> PositionState:
    if frame.empty:
        return PositionState()
    if len(frame) != 1:
        raise ValueError("position state artifact must contain exactly one state row")
    state_values = frame.iloc[0].astype(object).where(pd.notna(frame.iloc[0]), None).to_dict()
    return PositionState.model_validate(state_values)


@pandera_validate
def execution_event_from_frame(frame: pt.DataFrame[StrategyExecutionEvents]) -> PositionEvent | None:
    if frame.empty:
        return None
    if len(frame) != 1:
        raise ValueError("position stage consumes one ordered execution event per snapshot")
    event_values = frame.iloc[0].astype(object).where(pd.notna(frame.iloc[0]), None).to_dict()
    event_values["event_time"] = frame.index[0]
    return PositionEvent.model_validate(event_values)


@pandera_validate
def broker_calendar(frame: pt.DataFrame[BrokerCalendarRows]) -> pt.DataFrame[BrokerCalendarRows]:
    if len(frame) != 1:
        raise ValueError("position deadline requires exactly one next market close")
    return frame


@pandera_validate
def position_snapshot_frame(
    transition: PositionTransition,
    as_of: datetime,
) -> pt.DataFrame[PositionSnapshotRows]:
    index = pd.DatetimeIndex([pd.Timestamp(as_of)]).astype("datetime64[ns, UTC]")
    index.name = "date"
    state = transition.state.model_dump(mode="json")
    state["action"] = transition.action
    frame = pd.DataFrame([state], index=index)
    for column in (
        "entry_reference",
        "fill_price",
        "volume_lots",
        "stop_loss",
        "take_profit",
        "last_realized_net_pnl_usd",
    ):
        frame[column] = frame[column].astype("float64")
    frame["close_retry_count"] = frame["close_retry_count"].astype("int64")
    return frame


@pandera_validate
def realized_results_frame(
    transition: PositionTransition,
    event: PositionEvent | None,
    as_of: datetime,
) -> pt.DataFrame[RealizedTradeRows]:
    time = event.event_time if event is not None and event.kind == "closed" else as_of
    index = pd.DatetimeIndex([time] if transition.realized_net_pnl_usd is not None else [], tz="UTC")
    index = index.astype("datetime64[ns, UTC]")
    index.name = "date"
    values = [] if transition.realized_net_pnl_usd is None else [transition.realized_net_pnl_usd]
    return pd.DataFrame({"net_pnl_usd": pd.Series(values, index=index, dtype="float64")}, index=index)
