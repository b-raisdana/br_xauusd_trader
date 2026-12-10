from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
from pandera.errors import SchemaError, SchemaErrors
from pydantic import ValidationError

from application.use_cases.strategy_v1.contracts import OrderResult, PositionResult, SignalResult, StrategyContext
from application.use_cases.strategy_v1.ingress import StrategySnapshotIngress
from application.use_cases.strategy_v1.manifests import (
    InputFile,
    ManifestStage,
    StageManifest,
    StageResult,
    stage_manifest,
)
from application.use_cases.strategy_v1.position_service import PositionStageService
from application.use_cases.strategy_v1.stages import OrderStageService, SignalStageService
from config.config import app_config
from domain.schemas.xau_usd.strategy_v1 import StrategyExecutionEvents
from domain.xau_usd.strategy_v1.config import StrategyV1Config
from infrastructure.strategy_v1.artifact_store import ParquetArtifactStore
from infrastructure.strategy_v1.manifest_store import StageManifestStore
from infrastructure.strategy_v1.replay_input import ReplayInput, load_context
from presentation.strategy_v1.views import position_result_report


def _parser(prog: str = "xauusd-strategy") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog)
    commands = parser.add_subparsers(dest="command", required=True)

    def add_stage_arguments(stage: argparse.ArgumentParser) -> None:
        stage.add_argument("--manifest", type=Path, help="explicit previous-stage manifest; defaults to latest")
        stage.add_argument(
            "--data-dir",
            type=Path,
            default=(app_config.path_of_data / "strategy-v1").resolve(),
            help="strategy data root (default: DLF_DATA_ROOT/strategy-v1; DLF_DATA_ROOT defaults to project data/)",
        )

    def add_position_arguments(position: argparse.ArgumentParser) -> None:
        add_stage_arguments(position)
        position.add_argument("--format", choices=("text", "json"), default="text", help="stdout report format")

    validate = commands.add_parser("validate-config", help="validate strategy v1 JSON configuration")
    validate.add_argument("--config", type=Path, help="JSON config path; defaults to validated project values")

    signals = commands.add_parser("generate-signals", help="run the signal-generation stage")
    add_stage_arguments(signals)
    for name in ("bootstrap", "replay"):
        command = commands.add_parser(name)
        command.add_argument("--data-dir", type=Path, default=(app_config.path_of_data / "strategy-v1").resolve())
        command.add_argument("inputs", type=Path, nargs=1 if name == "bootstrap" else "+")
    orders = commands.add_parser("generate-orders", help="run the order-generation stage")
    add_stage_arguments(orders)
    position = commands.add_parser("manage-position", help="run position and order management")
    add_position_arguments(position)
    legacy_position = commands.add_parser("run-position-stage", help="compatibility alias for manage-position")
    add_position_arguments(legacy_position)
    return parser


def main(argv: Sequence[str] | None = None, *, prog: str = "xauusd-strategy") -> int:
    parser = _parser(prog)
    args = parser.parse_args(argv)
    try:
        if args.command == "validate-config":
            config = (
                StrategyV1Config()
                if args.config is None
                else StrategyV1Config.model_validate_json(
                    args.config.read_text(encoding="utf-8"),
                )
            )
            print(config.model_dump_json(indent=2))
            return 0

        data_root = _configured_strategy_data_root(args.data_dir)
        manifest_store = StageManifestStore(data_root)
        artifact_store = ParquetArtifactStore(data_root / "artifacts")

        if args.command in {"bootstrap", "replay"}:
            _run_replay(args.inputs, manifest_store, artifact_store, replay=args.command == "replay")
            return 0

        if args.command == "generate-signals":
            previous_path, previous = _previous_manifest(manifest_store, args.manifest, ("strategy_context",))
            if not isinstance(previous.result, StrategyContext):
                raise ValueError("Signal generation requires a strategy context")
            signals = SignalStageService(artifact_store).execute(previous.result)
            _write_result(manifest_store, signals, previous_path, "order_generation", previous.input_files)
            return 0

        if args.command == "generate-orders":
            previous_path, previous = _previous_manifest(manifest_store, args.manifest, ("signal_generation",))
            if not isinstance(previous.result, SignalResult):
                raise ValueError("Order generation requires a signal result")
            orders = OrderStageService(artifact_store).execute(previous.result)
            _write_result(manifest_store, orders, previous_path, "position_management")
            return 0

        previous_path, previous_manifest = _previous_manifest(
            manifest_store,
            args.manifest,
            ("order_generation",),
        )
        if not isinstance(previous_manifest.result, OrderResult):
            raise ValueError("the previous order-generation manifest must contain an OrderResult")
        incoming = previous_manifest.result
        result = PositionStageService(artifact_store).execute(incoming)
        output_manifest = stage_manifest(
            result,
            previous_manifest=previous_path,
            next_manifest=manifest_store.latest_path("signal_generation").resolve(),
        )
        manifest_path, latest_pointer_path = manifest_store.write(output_manifest)
        summary = _run_summary(previous_path, manifest_path, latest_pointer_path, output_manifest, result)
        if args.format == "json":
            print(json.dumps(summary, indent=2))
        else:
            print(_format_summary(summary))
            print(position_result_report(result))
        return 0
    except (OSError, ValidationError, ValueError, SchemaError, SchemaErrors) as error:
        parser.error(str(error))
    return 2


def _run_replay(
    inputs: Sequence[Path],
    manifests: StageManifestStore,
    artifacts: ParquetArtifactStore,
    *,
    replay: bool,
) -> None:
    previous: PositionResult | None = None
    previous_path: Path | None = None
    data_root = app_config.path_of_data.resolve()
    incoming: StrategyContext | PositionResult
    context_path: Path | None
    totals = {"signals": 0, "order_intents": 0, "realized_trades": 0, "net_pnl_usd": 0.0}
    provenance: dict[str, Any] = {
        "provenance_version": "1.0",
        "replay_id": uuid4().hex,
        "mode": "replay" if replay else "bootstrap",
        "snapshots": [],
        "reference_trace_comparison": {"status": "not_provided", "snapshots": []},
    }
    for item in inputs:
        path = item.resolve()
        descriptor = manifests.input_file_reference("snapshot", path)
        description = ReplayInput.model_validate_json(path.read_text(encoding="utf-8"))
        zones = manifests.input_file_reference("zones", path.parent / description.zones)
        sources = (
            descriptor,
            zones,
            *(
                manifests.input_file_reference(name, path.parent / source)
                for name in (
                    "ticks",
                    "candles_m5",
                    "candles_m15",
                    "account_and_costs",
                    "broker_calendar",
                    "execution_events",
                    "reference_execution_events",
                    "realized_history",
                )
                if (source := getattr(description, name)) is not None
            ),
        )
        context = load_context(path, artifacts, data_root, previous)
        if previous is None:
            incoming = context
            context_path = _write_result(manifests, context, None, "signal_generation", sources)
        else:
            incoming = StrategySnapshotIngress().append_snapshot(previous, context.snapshot)
            context_path = previous_path
        if replay:
            signals = SignalStageService(artifacts).execute(incoming)
            signal_path = _write_result(manifests, signals, context_path, "order_generation", sources)
            orders = OrderStageService(artifacts).execute(signals)
            order_path = _write_result(manifests, orders, signal_path, "position_management")
            previous = PositionStageService(artifacts).execute(orders)
            previous_path = _write_result(manifests, previous, order_path, "signal_generation")
            comparison = _compare_reference_events(
                path.parent / description.reference_execution_events
                if description.reference_execution_events is not None
                else None,
                artifacts.read_frame(context.snapshot.execution_events),
                data_root,
            )
            provenance["reference_trace_comparison"]["snapshots"].append(
                {"as_of": context.snapshot.as_of.isoformat(), **comparison}
            )
            signal_frame = artifacts.read_frame(signals.signals)
            since = signals.snapshot.previous_as_of
            totals["signals"] += len(signal_frame) if since is None else int((signal_frame.index > since).sum())
            totals["order_intents"] += orders.orders.row_count
            totals["realized_trades"] += previous.realized_results.row_count
            if previous.realized_results.row_count:
                totals["net_pnl_usd"] += float(artifacts.read_frame(previous.realized_results)["net_pnl_usd"].sum())
            provenance["snapshots"].append(
                {
                    "as_of": context.snapshot.as_of.isoformat(),
                    "previous_as_of": context.snapshot.previous_as_of.isoformat()
                    if context.snapshot.previous_as_of
                    else None,
                    "decision_artifacts": {
                        "signals": signals.signals.model_dump(mode="json"),
                        "order_intents": orders.orders.model_dump(mode="json"),
                        "risk_audit": orders.risk_audit.model_dump(mode="json"),
                        "signal_decisions": _artifact_records(artifacts, signals.signals),
                        "order_decisions": _artifact_records(artifacts, orders.orders),
                    },
                    "execution_artifacts": {
                        "events": context.snapshot.execution_events.model_dump(mode="json"),
                        "positions": previous.positions.model_dump(mode="json"),
                        "realized_results": previous.realized_results.model_dump(mode="json"),
                        "event_records": _artifact_records(artifacts, context.snapshot.execution_events),
                        "position_records": _artifact_records(artifacts, previous.positions),
                        "realized_records": _artifact_records(artifacts, previous.realized_results),
                    },
                    "source_files": [item.model_dump(mode="json") for item in sources],
                    "configuration": context.snapshot.config.model_dump(mode="json"),
                    "cost_and_execution_assumptions": {
                        "risk_terms_source": context.snapshot.account_and_costs.model_dump(mode="json"),
                        "stress_slippage_points_per_execution": (
                            context.snapshot.config.cost_stress_slippage_points_per_execution
                        ),
                        "average_spread_points_floor": context.snapshot.config.opo_xauusd_average_spread_points,
                        "execution_events_mode": description.execution_events_mode or "unspecified",
                    },
                },
            )
    if replay:
        comparison_results = provenance["reference_trace_comparison"]["snapshots"]
        statuses = {item["status"] for item in comparison_results}
        provenance["reference_trace_comparison"]["status"] = (
            "mismatch"
            if "mismatch" in statuses
            else "not_provided"
            if statuses == {"not_provided"}
            else "partial"
            if "not_provided" in statuses
            else "matched"
        )
        provenance["totals"] = totals
        provenance_path = manifests.root.parent / "replay-provenance" / f"{provenance['replay_id']}.json"
        provenance_path.parent.mkdir(parents=True, exist_ok=True)
        provenance_path.write_text(json.dumps(provenance, indent=2, default=str) + "\n", encoding="utf-8")
        totals["provenance"] = str(provenance_path.resolve())
        print(json.dumps(totals, indent=2))


def _artifact_records(artifacts: ParquetArtifactStore, reference: Any) -> list[dict[str, Any]]:
    frame = artifacts.read_frame(reference)
    if frame.empty:
        return []
    return json.loads(frame.reset_index().to_json(orient="records", date_format="iso", double_precision=15))


def _compare_reference_events(reference_path: Path | None, actual: pd.DataFrame, data_root: Path) -> dict[str, Any]:
    if reference_path is None:
        return {"status": "not_provided"}
    resolved = reference_path.resolve()
    if not resolved.is_relative_to(data_root):
        raise ValueError(f"Reference execution trace must be under {data_root}: {resolved}")
    expected = StrategyExecutionEvents.validate(pd.read_parquet(resolved), lazy=True)
    actual_records = _frame_records(actual)
    expected_records = _frame_records(expected)
    differences = [
        {"row": row, "fields": sorted(key for key in left.keys() | right.keys() if left.get(key) != right.get(key))}
        for row, (left, right) in enumerate(zip(actual_records, expected_records, strict=False))
        if left != right
    ]
    if len(actual_records) != len(expected_records):
        differences.append({"row_count": {"actual": len(actual_records), "reference": len(expected_records)}})
    return {
        "status": "matched" if not differences else "mismatch",
        "actual_event_count": len(actual_records),
        "reference_event_count": len(expected_records),
        "differences": differences,
    }


def _frame_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    if frame.empty:
        return []
    return json.loads(frame.reset_index().to_json(orient="records", date_format="iso", double_precision=15))


def _write_result(
    store: StageManifestStore,
    result: StageResult,
    previous: Path | None,
    next_stage: ManifestStage,
    sources: tuple[InputFile, ...] = (),
) -> Path:
    manifest = stage_manifest(
        result,
        previous_manifest=previous,
        next_manifest=store.latest_path(next_stage).resolve(),
        input_files=sources,
    )
    written, _ = store.write(manifest)
    print(f"{manifest.stage}: {written}")
    for item in manifest.generated_files:
        print(f"  {item.name}: {item.artifact.path} ({item.artifact.row_count} rows)")
    return written


def _previous_manifest(
    store: StageManifestStore,
    explicit_path: Path | None,
    allowed_stages: tuple[ManifestStage, ...],
) -> tuple[Path, StageManifest]:
    if explicit_path is not None:
        manifest_path, manifest = store.read(explicit_path)
        if manifest.stage not in allowed_stages:
            raise ValueError(f"input manifest stage {manifest.stage} is not one of {allowed_stages}: {manifest_path}")
        return manifest_path, manifest

    last_missing: FileNotFoundError | None = None
    for stage in allowed_stages:
        if not store.latest_path(stage).is_file():
            last_missing = FileNotFoundError(
                f"No latest {stage} manifest pointer exists: {store.latest_path(stage).resolve()}",
            )
            continue
        try:
            return store.latest(stage)
        except FileNotFoundError as error:
            last_missing = error
    if last_missing is not None:
        raise last_missing
    raise FileNotFoundError("No previous-stage manifest is available")


def _configured_strategy_data_root(path: Path) -> Path:
    data_root = path.resolve()
    configured_root = app_config.path_of_data.resolve()
    if not data_root.is_relative_to(configured_root):
        raise ValueError(f"strategy data directory must be under the configured data root: {data_root}")
    return data_root


def _run_summary(
    previous_path: Path,
    manifest_path: Path,
    latest_pointer_path: Path,
    manifest: StageManifest,
    result: PositionResult,
) -> dict[str, Any]:
    return {
        "stage": manifest.stage,
        "manifest_used": str(previous_path),
        "manifest_written": str(manifest_path),
        "latest_manifest_pointer": str(latest_pointer_path),
        "next_stage_manifest": str(manifest.next_manifest),
        "generated_files": {
            generated_file.name: str(generated_file.artifact.path) for generated_file in manifest.generated_files
        },
        "result": result.model_dump(mode="json"),
    }


def _format_summary(summary: dict[str, Any]) -> str:
    generated_files = summary["generated_files"]
    if not isinstance(generated_files, dict):
        raise TypeError("generated_files summary must be a mapping")
    lines = [
        f"Manifest used: {summary['manifest_used']}",
        f"Manifest written: {summary['manifest_written']}",
        f"Latest manifest pointer: {summary['latest_manifest_pointer']}",
        f"Next stage manifest: {summary['next_stage_manifest']}",
        "Generated files:",
    ]
    lines.extend(f"  {name}: {path}" for name, path in generated_files.items())
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
