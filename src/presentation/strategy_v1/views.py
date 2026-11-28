from application.use_cases.strategy_v1.contracts import PositionResult


def position_result_report(result: PositionResult) -> str:
    artifacts = {
        "positions": result.positions,
        "realized results": result.realized_results,
        "state": result.state,
    }
    lines = [
        "Position stage completed",
        f"Run: {result.run_id}",
        f"Symbol: {result.snapshot.symbol}",
        f"As of (UTC): {result.snapshot.as_of.isoformat()}",
    ]
    lines.extend(f"{name}: {reference.path} ({reference.row_count} rows)" for name, reference in artifacts.items())
    return "\n".join(lines)
