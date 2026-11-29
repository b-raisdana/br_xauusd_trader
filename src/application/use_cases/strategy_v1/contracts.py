from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from domain.xau_usd.strategy_v1.config import StrategyV1Config


class ArtifactReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: Path
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    schema_id: str = Field(min_length=1)
    row_count: int = Field(ge=0)
    index_names: tuple[str | None, ...]
    columns: tuple[str, ...]


class LimitIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    signal_id: str
    direction: Literal["buy", "sell"]
    entry_reference: float
    volume_lots: float
    stop_loss: float
    take_profit: float
    expires_at: datetime


class StrategySnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    snapshot_id: str = Field(min_length=1)
    as_of: datetime
    symbol: str = Field(min_length=1)
    broker: str = Field(min_length=1)
    ticks: ArtifactReference
    candles_m5: ArtifactReference
    candles_m15: ArtifactReference
    zones: ArtifactReference
    account_and_costs: ArtifactReference
    broker_calendar: ArtifactReference
    execution_events: ArtifactReference

    startup_at: datetime | None = None
    previous_as_of: datetime | None = None
    realized_history: ArtifactReference | None = None
    limit_intent: LimitIntent | None = None
    pending_limit_expires_at: datetime | None = None
    consumed_signal_ids: tuple[str, ...] = ()
    reverse_signal_id: str | None = None
    consecutive_budget_basis_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    config: StrategyV1Config = Field(default_factory=StrategyV1Config)

    @model_validator(mode="after")
    def check_startup(self) -> StrategySnapshot:
        if self.startup_at is not None and self.startup_at > self.as_of:
            raise ValueError("startup_at must be no later than as_of")
        if self.previous_as_of is not None and self.previous_as_of >= self.as_of:
            raise ValueError("previous_as_of must precede as_of")
        return self

    @field_validator("as_of", "startup_at", "previous_as_of", "pending_limit_expires_at")
    @classmethod
    def require_utc(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() != timedelta(0):
            raise ValueError("as_of must be expressed in UTC")
        return value


class StrategyContext(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: str = "1.0"
    run_id: str = Field(min_length=1)
    snapshot: StrategySnapshot
    state: ArtifactReference


class SignalResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: str = "1.0"
    run_id: str = Field(min_length=1)
    snapshot: StrategySnapshot
    signals: ArtifactReference
    state: ArtifactReference
    rejections: ArtifactReference


class OrderResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: str = "1.0"
    run_id: str = Field(min_length=1)
    snapshot: StrategySnapshot
    signal_result: ArtifactReference
    orders: ArtifactReference
    risk_audit: ArtifactReference
    state: ArtifactReference


class PositionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: str = "1.0"
    run_id: str = Field(min_length=1)
    snapshot: StrategySnapshot
    order_result: ArtifactReference
    positions: ArtifactReference
    realized_results: ArtifactReference
    state: ArtifactReference
