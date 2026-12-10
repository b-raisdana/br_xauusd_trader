from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from application.contracts.strategy_v1_position import position_state_frame
from application.use_cases.strategy_v1.contracts import (
    ArtifactReference,
    PositionResult,
    StrategyContext,
    StrategySnapshot,
)
from domain.xau_usd.strategy_v1.config import StrategyV1Config
from domain.xau_usd.strategy_v1.position import PositionState
from infrastructure.strategy_v1.artifact_store import ParquetArtifactStore
from infrastructure.strategy_v1.zone_source import CsvZoneSource


class ReplayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: datetime
    startup_at: datetime | None = None
    broker: str
    symbol: str
    ticks: Path
    candles_m5: Path
    candles_m15: Path
    zones: Path
    account_and_costs: Path | None = None
    broker_calendar: Path | None = None
    execution_events: Path | None = None
    execution_events_mode: Literal["recorded", "simulated"] | None = None
    reference_execution_events: Path | None = None
    realized_history: Path | None = None
    consecutive_budget_basis_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    config: StrategyV1Config = StrategyV1Config()


def load_context(
    input_path: Path,
    store: ParquetArtifactStore,
    data_root: Path,
    previous: PositionResult | None = None,
) -> StrategyContext:
    description = ReplayInput.model_validate_json(input_path.read_text(encoding="utf-8"))
    if previous is None and description.startup_at is None:
        raise ValueError("The first snapshot requires startup_at")
    if previous is not None and description.realized_history is not None:
        raise ValueError("Only the first replay snapshot can seed realized history")

    def source(path: Path) -> Path:
        resolved = (input_path.parent / path).resolve()
        if not resolved.is_relative_to(data_root):
            raise ValueError(f"Replay input must be under {data_root}: {resolved}")
        return resolved

    def artifact(name: str, path: Path | None) -> ArtifactReference:
        frame = pd.DataFrame() if path is None else pd.read_parquet(source(path))
        return store.write_frame(frame, schema_id=f"strategy-v1.{name}.1")

    zones_path = source(description.zones)
    zones = CsvZoneSource().load_zones(zones_path)
    previous_snapshot = previous.snapshot if previous is not None else None
    snapshot = StrategySnapshot(
        snapshot_id=uuid4().hex,
        as_of=description.as_of,
        startup_at=previous_snapshot.startup_at if previous_snapshot else description.startup_at,
        broker=description.broker,
        symbol=description.symbol,
        config=description.config,
        consecutive_budget_basis_usd=description.consecutive_budget_basis_usd,
        ticks=artifact("ticks", description.ticks),
        candles_m5=artifact("candles-m5", description.candles_m5),
        candles_m15=artifact("candles-m15", description.candles_m15),
        zones=store.write_frame(zones, schema_id="strategy-v1.zones.1"),
        account_and_costs=artifact("risk-terms", description.account_and_costs),
        broker_calendar=artifact("calendar", description.broker_calendar),
        execution_events=artifact("execution-events", description.execution_events),
        realized_history=(
            previous_snapshot.realized_history
            if previous_snapshot
            else artifact("realized-history", description.realized_history)
            if description.realized_history
            else None
        ),
    )
    return StrategyContext(
        run_id=previous.run_id if previous else uuid4().hex,
        snapshot=snapshot,
        state=previous.state
        if previous
        else store.write_frame(
            position_state_frame(PositionState(), snapshot.as_of),
            schema_id="strategy-v1.position-state.1",
        ),
    )
