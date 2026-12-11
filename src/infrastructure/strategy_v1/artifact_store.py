import re
import secrets
import string
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path

import pandas as pd

from application.use_cases.strategy_v1.contracts import ArtifactReference
from br_pre_commit import pandera_validate


class ParquetArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    @pandera_validate(allow_pandas_dataframe=True)
    def read_frame(self, reference: ArtifactReference) -> pd.DataFrame:
        if not reference.path.is_file():
            raise FileNotFoundError(f"Artifact is missing: {reference.path}")
        if self._sha256(reference.path) != reference.sha256:
            raise ValueError(f"Artifact digest mismatch: {reference.path}")
        frame = pd.read_parquet(reference.path)
        if len(frame) != reference.row_count:
            raise ValueError(f"Artifact row count mismatch: {reference.path}")
        if tuple(frame.index.names) != reference.index_names:
            raise ValueError(f"Artifact index schema mismatch: {reference.path}")
        if tuple(frame.columns) != reference.columns:
            raise ValueError(f"Artifact column schema mismatch: {reference.path}")
        return frame

    @pandera_validate(allow_pandas_dataframe=True)
    def write_frame(self, frame: pd.DataFrame, *, schema_id: str) -> ArtifactReference:
        if not schema_id.strip():
            raise ValueError("schema_id must not be empty")
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._reserve_artifact_path(schema_id)
        temporary_path = path.with_name(f"{path.name}.tmp")
        try:
            frame.to_parquet(temporary_path, engine="pyarrow", index=True, compression="zstd")
            temporary_path.replace(path)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            raise
        return ArtifactReference(
            path=path,
            sha256=self._sha256(path),
            schema_id=schema_id,
            row_count=len(frame),
            index_names=tuple(frame.index.names),
            columns=tuple(frame.columns),
        )

    def _reserve_artifact_path(self, schema_id: str) -> Path:
        alphabet = string.ascii_letters + string.digits
        schema_name = schema_id.removeprefix("strategy-v1.")
        schema_name = re.sub(r"[^A-Za-z0-9._-]", "-", schema_name).strip("._-") or "artifact"
        for _ in range(10):
            timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")[:-3] + "Z"
            suffix = "".join(secrets.choice(alphabet) for _ in range(7))
            path = self.root / f"{timestamp}_{schema_name}_{suffix}.parquet"
            try:
                path.touch(exist_ok=False)
            except FileExistsError:
                continue
            return path
        raise FileExistsError("Could not reserve a unique timestamped artifact path after 10 attempts")

    @staticmethod
    def _sha256(path: Path) -> str:
        with path.open("rb") as source:
            return file_digest(source, "sha256").hexdigest()
