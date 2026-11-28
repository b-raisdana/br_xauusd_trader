from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import ValidationError

from application.use_cases.strategy_v1.contracts import OrderResult, PositionResult
from application.use_cases.strategy_v1.manifests import ManifestStage, StageManifest, stage_manifest
from application.use_cases.strategy_v1.position_service import PositionStageService
from config.config import app_config
from domain.xau_usd.strategy_v1.config import StrategyV1Config
from infrastructure.strategy_v1.artifact_store import ParquetArtifactStore
from infrastructure.strategy_v1.manifest_store import StageManifestStore
from infrastructure.strategy_v1.zone_source import CsvZoneSource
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
    signals.add_argument(
        "--data-dir",
        type=Path,
        default=(app_config.path_of_data / "strategy-v1").resolve(),
        help="strategy data root (default: DLF_DATA_ROOT/strategy-v1; DLF_DATA_ROOT defaults to project data/)",
    )
    signals.add_argument(
        "--zones",
        type=Path,
        default=app_config.path_of_data / "ranges.csv",
        help="zone CSV (default: DLF_DATA_ROOT/ranges.csv)",
    )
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

        if args.command == "generate-signals":
            zones_path = args.zones.resolve()
            configured_data_root = app_config.path_of_data.resolve()
            if not zones_path.is_relative_to(configured_data_root):
                raise ValueError(f"zone CSV must be under the configured data root: {zones_path}")
            zones = CsvZoneSource().load_zones(zones_path)
            zone_dates = zones.index.get_level_values("date")
            first_day = zone_dates.min().normalize()
            last_day = zone_dates.max().normalize()
            start = first_day.to_pydatetime().replace(tzinfo=UTC)
            end = (last_day + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)).to_pydatetime()
            print(f"Zone file: {zones_path}")
            print(f"Active zones: {len(zones)}")
            print(f"Zone date span (UTC, inclusive): {start.isoformat()} .. {end.isoformat()}")
            print(f"Calendar days: {(last_day - first_day).days + 1}")
            parser.error(
                "full signal-generation use case is not implemented; "
                "no signal artifacts or output manifest were written",
            )
        if args.command == "generate-orders":
            store = StageManifestStore(_configured_strategy_data_root(args.data_dir))
            previous_path, _ = _previous_manifest(store, args.manifest, ("signal_generation",))
            print(f"Manifest used: {previous_path}")
            parser.error("order-generation use case and snapshot orchestration are not implemented yet")

        data_root = _configured_strategy_data_root(args.data_dir)
        manifest_store = StageManifestStore(data_root)
        previous_path, previous_manifest = _previous_manifest(
            manifest_store,
            args.manifest,
            ("order_generation",),
        )
        if not isinstance(previous_manifest.result, OrderResult):
            raise ValueError("the previous order-generation manifest must contain an OrderResult")
        incoming = previous_manifest.result
        artifact_root = data_root / "artifacts" / "position_management" / incoming.run_id
        artifact_store = ParquetArtifactStore(artifact_root)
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
    except (OSError, ValidationError, ValueError) as error:
        parser.error(str(error))
    return 2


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
