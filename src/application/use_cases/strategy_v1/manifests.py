from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import ArtifactReference, OrderResult, PositionResult, SignalResult, StrategyContext

ManifestStage = Literal[
    "strategy_context",
    "signal_generation",
    "order_generation",
    "position_management",
]
StageResult = StrategyContext | SignalResult | OrderResult | PositionResult


class GeneratedFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    artifact: ArtifactReference


class InputFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    path: Path
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class StageManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest_version: Literal["1.0"] = "1.0"
    stage: ManifestStage
    run_id: str = Field(min_length=1)
    created_at: datetime
    previous_manifest: Path | None
    next_manifest: Path
    input_files: tuple[InputFile, ...] = ()
    generated_files: tuple[GeneratedFile, ...]
    result: StageResult

    @model_validator(mode="after")
    def validate_stage_result(self) -> StageManifest:
        result_stage, expected_files = stage_result_files(self.result)
        if self.stage != result_stage:
            raise ValueError(f"manifest stage {self.stage} does not match result type {result_stage}")
        if self.run_id != self.result.run_id:
            raise ValueError("manifest run_id must match its result")
        if self.created_at.utcoffset() != timedelta(0):
            raise ValueError("manifest created_at must be expressed in UTC")
        if self.generated_files != expected_files:
            raise ValueError("generated_files must exactly match the stage result artifacts")
        if self.stage == "signal_generation" and not any(item.name == "zones" for item in self.input_files):
            raise ValueError("signal-generation manifest must identify its zone input file")
        if self.stage in {"order_generation", "position_management"} and self.previous_manifest is None:
            raise ValueError(f"{self.stage} manifest must reference its preceding stage manifest")
        next_stage: dict[ManifestStage, ManifestStage] = {
            "strategy_context": "signal_generation",
            "signal_generation": "order_generation",
            "order_generation": "position_management",
            "position_management": "signal_generation",
        }
        if self.next_manifest.name != "latest.json" or self.next_manifest.parent.name != next_stage[self.stage]:
            raise ValueError("next_manifest must point to the next stage's latest.json")
        return self


class LatestManifestPointer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    stage: ManifestStage
    manifest_path: Path
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    updated_at: datetime


def stage_result_files(result: StageResult) -> tuple[ManifestStage, tuple[GeneratedFile, ...]]:
    stage: ManifestStage
    if isinstance(result, StrategyContext):
        stage, references = "strategy_context", {}
    elif isinstance(result, SignalResult):
        stage, references = (
            "signal_generation",
            {
                "signals": result.signals,
                "state": result.state,
                "rejections": result.rejections,
            },
        )
    elif isinstance(result, OrderResult):
        stage, references = (
            "order_generation",
            {
                "orders": result.orders,
                "risk_audit": result.risk_audit,
                "state": result.state,
            },
        )
    elif isinstance(result, PositionResult):
        stage, references = (
            "position_management",
            {
                "positions": result.positions,
                "realized_results": result.realized_results,
                "state": result.state,
            },
        )
    else:
        raise TypeError(f"Unsupported stage result: {type(result).__name__}")
    files = tuple(GeneratedFile(name=name, artifact=reference) for name, reference in sorted(references.items()))
    return stage, files


def stage_result_artifacts(result: StageResult) -> tuple[ArtifactReference, ...]:
    snapshot = result.snapshot
    snapshot_artifacts: tuple[ArtifactReference, ...] = (
        snapshot.ticks,
        snapshot.candles_m5,
        snapshot.candles_m15,
        snapshot.zones,
        snapshot.account_and_costs,
        snapshot.broker_calendar,
        snapshot.execution_events,
    )
    if snapshot.realized_history is not None:
        snapshot_artifacts: tuple[ArtifactReference, ...] = (*snapshot_artifacts, snapshot.realized_history)
    if isinstance(result, StrategyContext):
        return (*snapshot_artifacts, result.state)
    if isinstance(result, SignalResult):
        return (*snapshot_artifacts, result.signals, result.state, result.rejections)
    if isinstance(result, OrderResult):
        return (*snapshot_artifacts, result.signal_result, result.orders, result.risk_audit, result.state)
    if isinstance(result, PositionResult):
        return (*snapshot_artifacts, result.order_result, result.positions, result.realized_results, result.state)
    raise TypeError(f"Unsupported stage result: {type(result).__name__}")


def stage_manifest(
    result: StageResult,
    *,
    previous_manifest: Path | None,
    next_manifest: Path,
    input_files: tuple[InputFile, ...] = (),
) -> StageManifest:
    stage, generated_files = stage_result_files(result)
    return StageManifest(
        stage=stage,
        run_id=result.run_id,
        created_at=datetime.now(UTC),
        previous_manifest=previous_manifest,
        next_manifest=next_manifest,
        input_files=input_files,
        generated_files=generated_files,
        result=result,
    )
