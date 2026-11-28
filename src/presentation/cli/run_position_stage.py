from __future__ import annotations

import sys
from collections.abc import Sequence

from presentation.cli.strategy_v1 import main as strategy_main


def main(argv: Sequence[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    return strategy_main(["run-position-stage", *arguments], prog="xauusd-run-position-stage")


if __name__ == "__main__":
    sys.exit(main())
