from .contracts import PositionResult, StrategySnapshot


class StrategySnapshotIngress:
    def append_snapshot(self, previous: PositionResult, snapshot: StrategySnapshot) -> PositionResult:
        prior = previous.snapshot
        if snapshot.as_of <= prior.as_of:
            raise ValueError("Snapshot time must advance")
        if (snapshot.symbol, snapshot.broker, snapshot.config) != (prior.symbol, prior.broker, prior.config):
            raise ValueError("Snapshot identity and config must remain fixed within a replay")
        return previous.model_copy(
            update={
                "snapshot": snapshot.model_copy(
                    update={
                        "startup_at": prior.startup_at or prior.as_of,
                        "previous_as_of": prior.as_of,
                        "limit_intent": prior.limit_intent,
                        "pending_limit_expires_at": prior.pending_limit_expires_at,
                        "consumed_signal_ids": prior.consumed_signal_ids,
                        "reverse_signal_id": prior.reverse_signal_id,
                        "consecutive_budget_basis_usd": prior.consecutive_budget_basis_usd,
                        "realized_history": prior.realized_history,
                    }
                )
            },
        )
