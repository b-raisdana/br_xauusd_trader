from __future__ import annotations

from datetime import UTC
from hashlib import file_digest
from pathlib import Path
from uuid import uuid4

from application.use_cases.strategy_v1.manifests import (
    InputFile,
    LatestManifestPointer,
    ManifestStage,
    StageManifest,
    stage_result_artifacts,
)


class StageManifestStore:
    def __init__(self, data_root: Path) -> None:
        self.root = data_root / "manifests"

    def latest_path(self, stage: ManifestStage) -> Path:
        return self.root / stage / "latest.json"

    def input_file_reference(self, name: str, path: Path) -> InputFile:
        input_path = path.resolve()
        if not input_path.is_relative_to(self.root.parent.parent.resolve()):
            raise ValueError(f"Input file must be under the configured data root: {input_path}")
        if not input_path.is_file():
            raise FileNotFoundError(f"Input file is missing: {input_path}")
        return InputFile(name=name, path=input_path, sha256=self._sha256(input_path))

    def latest(self, stage: ManifestStage) -> tuple[Path, StageManifest]:
        pointer_path = self.latest_path(stage)
        if not pointer_path.is_file():
            raise FileNotFoundError(f"No latest {stage} manifest pointer exists: {pointer_path.resolve()}")
        pointer = LatestManifestPointer.model_validate_json(pointer_path.read_text(encoding="utf-8"))
        if pointer.stage != stage:
            raise ValueError(f"Latest manifest pointer has stage {pointer.stage}, expected {stage}: {pointer_path}")
        manifest_path = pointer.manifest_path
        if not manifest_path.is_absolute():
            manifest_path = (pointer_path.parent / manifest_path).resolve()
        if not manifest_path.resolve().is_relative_to(pointer_path.parent.resolve()):
            raise ValueError(f"Latest manifest must be inside its stage directory: {manifest_path}")
        return self.read(manifest_path, expected_stage=stage, expected_sha256=pointer.manifest_sha256)

    def read(
        self,
        path: Path,
        *,
        expected_stage: ManifestStage | None = None,
        expected_sha256: str | None = None,
    ) -> tuple[Path, StageManifest]:
        manifest_path = path.resolve()
        if not manifest_path.is_relative_to(self.root.resolve()):
            raise ValueError(f"Input manifest must be under the configured data root: {manifest_path}")
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Manifest is missing: {manifest_path}")
        if expected_sha256 is not None and self._sha256(manifest_path) != expected_sha256:
            raise ValueError(f"Manifest digest mismatch: {manifest_path}")
        manifest = StageManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        if manifest_path.parent.name != manifest.stage:
            raise ValueError(f"Manifest path is under {manifest_path.parent.name}, but its stage is {manifest.stage}")
        if expected_stage is not None and manifest.stage != expected_stage:
            raise ValueError(f"Manifest stage is {manifest.stage}, expected {expected_stage}: {manifest_path}")
        outside_data = [
            artifact.path
            for artifact in stage_result_artifacts(manifest.result)
            if not artifact.path.resolve().is_relative_to(self.root.parent.parent.resolve())
        ]
        outside_data.extend(
            input_file.path
            for input_file in manifest.input_files
            if not input_file.path.resolve().is_relative_to(self.root.parent.parent.resolve())
        )
        if outside_data:
            raise ValueError(f"Manifest artifacts must be under the configured data root: {outside_data}")
        return manifest_path, manifest

    def write(self, manifest: StageManifest) -> tuple[Path, Path]:
        data_root = self.root.parent.resolve()
        if manifest.previous_manifest is not None and not manifest.previous_manifest.resolve().is_relative_to(
            self.root.resolve(),
        ):
            raise ValueError("previous manifest must be under the configured data root")
        expected_previous: dict[ManifestStage, ManifestStage] = {
            "order_generation": "signal_generation",
            "position_management": "order_generation",
        }
        if manifest.stage in expected_previous:
            if manifest.previous_manifest is None:
                raise ValueError(f"{manifest.stage} output requires a predecessor manifest")
            _, previous = self.read(manifest.previous_manifest, expected_stage=expected_previous[manifest.stage])
            if previous.result.run_id != manifest.run_id:
                raise ValueError("pipeline stages must keep the same run_id")
        outside_input = [
            input_file.path
            for input_file in manifest.input_files
            if not input_file.path.resolve().is_relative_to(data_root.parent)
        ]
        if outside_input:
            raise ValueError(f"Input files must be under the configured data root: {outside_input}")
        if not manifest.next_manifest.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("next manifest path must be under the configured data root")
        outside_data = [
            generated_file.artifact.path
            for generated_file in manifest.generated_files
            if not generated_file.artifact.path.resolve().is_relative_to(data_root)
        ]
        if outside_data:
            raise ValueError(f"Generated files must be under the configured data root: {outside_data}")
        manifest_dir = self.root / manifest.stage
        manifest_dir.mkdir(parents=True, exist_ok=True)
        file_name = f"{manifest.created_at.astimezone(UTC).strftime('%Y%m%dT%H%M%S%f')}-{uuid4().hex}.json"
        manifest_path = (manifest_dir / file_name).resolve()
        self._atomic_write(manifest_path, manifest.model_dump_json(indent=2) + "\n")
        pointer = LatestManifestPointer(
            stage=manifest.stage,
            manifest_path=manifest_path,
            manifest_sha256=self._sha256(manifest_path),
            updated_at=manifest.created_at,
        )
        pointer_path = self.latest_path(manifest.stage).resolve()
        self._atomic_write(pointer_path, pointer.model_dump_json(indent=2) + "\n")
        return manifest_path, pointer_path

    @staticmethod
    def _atomic_write(path: Path, contents: str) -> None:
        temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
        temporary.write_text(contents, encoding="utf-8", newline="\n")
        temporary.replace(path)

    @staticmethod
    def _sha256(path: Path) -> str:
        with path.open("rb") as source:
            return file_digest(source, "sha256").hexdigest()
