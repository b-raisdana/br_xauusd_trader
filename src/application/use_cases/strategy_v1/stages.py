from datetime import timedelta
from typing import Literal

import pandas as pd
from pandera.errors import SchemaError, SchemaErrors
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from application.ports.strategy_v1 import ArtifactStore
from domain.schemas.xau_usd.strategy_v1 import SignalCandidateRows
from domain.xau_usd.strategy_v1.candidates import daily_signal_candidates
from domain.xau_usd.strategy_v1.config import StrategyV1Config
from domain.xau_usd.strategy_v1.orders import limit_price_is_ready, prepare_order_prices
from domain.xau_usd.strategy_v1.position import PositionStatus
from domain.xau_usd.strategy_v1.risk import (
    per_order_riskable_money,
    remaining_consecutive_loss_budget,
    remaining_daily_loss_budget,
    size_order_by_risk,
)

from .contracts import OrderResult, PositionResult, SignalResult, StrategyContext
from .position_service import broker_calendar, state_from_frame


class RecordedRiskTerms(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    symbol: str
    broker: str
    currency: str
    equity_usd: float = Field(gt=0)
    free_margin_usd: float = Field(ge=0)
    loss_per_price_dollar_per_lot: float = Field(gt=0)
    estimated_cost_per_lot_usd: float = Field(ge=0)
    margin_per_lot_usd: float = Field(gt=0)
    volume_min_lots: float = Field(gt=0)
    volume_max_lots: float = Field(gt=0)
    volume_step_lots: float = Field(gt=0)
    minimum_protection_distance: float = Field(ge=0)


class SignalStageService:
    def __init__(self, store: ArtifactStore) -> None:
        self.store = store

    def execute(self, incoming: StrategyContext | PositionResult) -> SignalResult:
        snapshot = incoming.snapshot
        ticks = self.store.read_frame(snapshot.ticks)
        m5 = self.store.read_frame(snapshot.candles_m5)
        m15 = self.store.read_frame(snapshot.candles_m15)
        zones = self.store.read_frame(snapshot.zones)
        for frame in (ticks, m5, m15):
            for level, expected in (("symbol", snapshot.symbol), ("broker", snapshot.broker)):
                if level in frame.index.names and not frame.index.get_level_values(level).isin([expected]).all():
                    raise ValueError(f"Market data does not match snapshot {level}")
        for frame, minutes in (
            (m5, snapshot.config.m5_timeframe_minutes),
            (m15, snapshot.config.m15_timeframe_minutes),
        ):
            if not frame.index.get_level_values("timeframe").isin([f"{minutes}min"]).all():
                raise ValueError(f"Expected {minutes}min candles")

        startup = snapshot.startup_at or snapshot.as_of
        times = ticks.index.get_level_values("precise_time")
        zone_dates = zones.index.get_level_values("date")
        dates = zone_dates.unique()
        dates = dates[
            (dates >= pd.Timestamp(startup).normalize()) & (dates <= pd.Timestamp(snapshot.as_of).normalize())
        ]
        frames = [
            daily_signal_candidates(
                ticks.loc[times.floor("D") == date],
                m5,
                m15,
                zones.loc[zone_dates == date],
                startup,
                snapshot.as_of,
                snapshot.config,
            )
            for date in dates
        ]
        signals = (
            pd.concat(frames)
            if frames
            else daily_signal_candidates(
                ticks.iloc[:0],
                m5,
                m15,
                zones.iloc[:0],
                startup,
                snapshot.as_of,
                snapshot.config,
            )
        )
        rejections = pd.DataFrame({"reason": ["no_confirmed_signal"]} if signals.empty else {"reason": []})
        return SignalResult(
            run_id=incoming.run_id,
            snapshot=snapshot,
            signals=self.store.write_frame(signals, schema_id="strategy-v1.signals.1"),
            state=incoming.state,
            rejections=self.store.write_frame(rejections, schema_id="strategy-v1.signal-decisions.1"),
        )


class OrderStageService:
    def __init__(self, store: ArtifactStore) -> None:
        self.store = store

    def execute(self, incoming: SignalResult) -> OrderResult:
        snapshot = incoming.snapshot
        signals = SignalCandidateRows.validate(self.store.read_frame(incoming.signals), lazy=True)
        state = state_from_frame(self.store.read_frame(incoming.state))
        valid = signals.loc[(signals.index <= snapshot.as_of) & signals["expires_at"].gt(snapshot.as_of)]
        valid = valid.loc[~valid["signal_id"].isin(snapshot.consumed_signal_ids)]
        decision: dict[str, str | float] = {"reason": "no_active_signal"}
        if snapshot.execution_events.row_count:
            decision = {"reason": "execution_event_pending"}
        elif snapshot.limit_intent is not None:
            decision = {
                "reason": (
                    "waiting_for_limit_acknowledgement"
                    if snapshot.as_of < snapshot.limit_intent.expires_at
                    else "waiting_for_limit_reconciliation"
                ),
                "signal_id": snapshot.limit_intent.signal_id,
            }
        elif not valid.empty:
            if state.status == PositionStatus.OPEN:
                opposite = valid.loc[valid["direction"].ne(state.direction)]
                if state.opened_at is not None:
                    opposite = opposite.loc[opposite.index >= state.opened_at]
                decision = (
                    {"reason": "already_open"}
                    if opposite.empty
                    else {
                        "reason": "opposite_signal",
                        "action": "request_close",
                        "signal_id": str(opposite.iloc[0]["signal_id"]),
                    }
                )
            elif state.status == PositionStatus.FLAT:
                reverse = valid.loc[valid["signal_id"].eq(snapshot.reverse_signal_id)]
                if not reverse.empty:
                    valid = reverse
                signal = valid.iloc[0]
                decision = {"reason": "risk_input_invalid", "signal_id": str(signal["signal_id"])}
                try:
                    decision.update(self._prepare(incoming, signal, valid.index[0]))
                except (ValidationError, ValueError, OSError, KeyError, SchemaError, SchemaErrors) as error:
                    decision["detail"] = str(error)
            else:
                decision = {"reason": "active_order_or_close"}
        orders = (
            pd.DataFrame([decision])
            if decision.get("action")
            else pd.DataFrame(
                {"action": pd.Series(dtype="str")},
            )
        )
        basis = decision.get("consecutive_budget_basis_usd")
        if isinstance(basis, float):
            snapshot = snapshot.model_copy(update={"consecutive_budget_basis_usd": basis})
        return OrderResult(
            run_id=incoming.run_id,
            snapshot=snapshot,
            signal_result=incoming.signals,
            orders=self.store.write_frame(orders, schema_id="strategy-v1.order-intents.1"),
            risk_audit=self.store.write_frame(pd.DataFrame([decision]), schema_id="strategy-v1.risk-audit.1"),
            state=incoming.state,
        )

    def _prepare(
        self,
        incoming: SignalResult,
        signal: pd.Series,
        signal_time: pd.Timestamp,
    ) -> dict[str, str | float]:
        snapshot = incoming.snapshot
        config: StrategyV1Config = snapshot.config
        calendar = broker_calendar(self.store.read_frame(snapshot.broker_calendar))
        cutoff = calendar.index[0] - timedelta(seconds=config.market_close_entry_cutoff_seconds)
        if not bool(calendar.iloc[0]["broker_open"]) or snapshot.as_of >= cutoff:
            return {"reason": "market_cutoff"}
        ticks = self.store.read_frame(snapshot.ticks)
        quote_times = ticks.index.get_level_values("precise_time")
        quotes = ticks.loc[(quote_times >= signal_time) & (quote_times <= snapshot.as_of)]
        if quotes.empty or (
            snapshot.previous_as_of is not None
            and quotes.index.get_level_values("precise_time")[-1] <= snapshot.previous_as_of
        ):
            return {"reason": "missing_quote"}
        quote = quotes.iloc[-1]
        direction: Literal["buy", "sell"] = "buy" if signal["direction"] == "buy" else "sell"
        entry = float(signal["entry_reference"])
        if not limit_price_is_ready(
            direction=direction,
            bid=float(quote["bid"]),
            ask=float(quote["ask"]),
            entry_reference=entry,
            config=config,
        ):
            return {"reason": "waiting_for_limit_band"}

        risk = self.store.read_frame(snapshot.account_and_costs)
        if len(risk) != 1 or risk.index[0] != snapshot.as_of or snapshot.realized_history is None:
            return {"reason": "missing_or_stale_risk_snapshot"}
        terms = RecordedRiskTerms.model_validate(risk.iloc[0].to_dict())
        if (terms.symbol, terms.broker, terms.currency) != (snapshot.symbol, snapshot.broker, "USD"):
            return {"reason": "risk_snapshot_identity_mismatch"}

        zones = self.store.read_frame(snapshot.zones)
        zone = zones.loc[(signal_time.normalize(), str(signal["zone_id"]))]
        prices = prepare_order_prices(
            zones,
            snapshot.as_of,
            direction,
            entry,
            float(zone["lower"]),
            float(zone["upper"]),
            config,
        )
        if not prices.accepted or prices.stop_loss is None or prices.take_profit is None:
            return {"reason": prices.reason}
        if min(abs(entry - prices.stop_loss), abs(entry - prices.take_profit)) < terms.minimum_protection_distance:
            return {"reason": "broker_protection_distance"}

        history = self.store.read_frame(snapshot.realized_history)
        if (history.index > snapshot.as_of).any():
            return {"reason": "future_realized_result"}
        budget = per_order_riskable_money(terms.equity_usd)
        daily = remaining_daily_loss_budget(history, snapshot.as_of, budget)
        basis = snapshot.consecutive_budget_basis_usd
        if basis is None:
            if not history.empty and history.sort_index()["net_pnl_usd"].iloc[-1] <= -1.0:
                return {"reason": "missing_consecutive_budget_basis"}
            basis = budget
        consecutive = remaining_consecutive_loss_budget(history, basis)
        importance = {"low": 0.0, "normal": 0.3, "high": 1.0}[str(zone["importance_class"])]
        sizing = size_order_by_risk(
            equity_usd=terms.equity_usd,
            importance=importance,
            profit_at_sl_per_lot_usd=-terms.loss_per_price_dollar_per_lot * prices.stop_loss_distance,
            estimated_cost_per_lot_usd=terms.estimated_cost_per_lot_usd,
            volume_min_lots=terms.volume_min_lots,
            volume_max_lots=terms.volume_max_lots,
            volume_step_lots=terms.volume_step_lots,
            free_margin_usd=terms.free_margin_usd,
            margin_per_lot_usd=terms.margin_per_lot_usd,
            per_order_budget_usd=budget,
            remaining_daily_budget_usd=daily,
            remaining_consecutive_budget_usd=consecutive,
            config=config,
        )
        audit: dict[str, str | float] = {
            "reason": sizing.reason,
            "estimated_risk_usd": sizing.estimated_risk_usd,
            "remaining_daily_budget_usd": daily,
            "remaining_consecutive_budget_usd": consecutive,
            "consecutive_budget_basis_usd": basis,
        }
        if sizing.accepted:
            audit.update(
                action="prepare_limit",
                direction=direction,
                entry_reference=entry,
                stop_loss=prices.stop_loss,
                take_profit=prices.take_profit,
                volume_lots=sizing.volume_lots,
                expires_at=min(signal["expires_at"], cutoff).isoformat(),
            )
        return audit
