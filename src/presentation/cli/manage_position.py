from __future__ import annotations

import sys
from collections.abc import Sequence

from presentation.cli.strategy_v1 import main as strategy_main


def main(argv: Sequence[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    return strategy_main(["manage-position", *arguments], prog="xauusd-manage-position")


if __name__ == "__main__":
    sys.exit(main())
