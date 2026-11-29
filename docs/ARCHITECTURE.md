# Architecture and task map

## DDD boundaries

- **Domain** (`src/domain/xau_usd/strategy_v1/`) owns strategy configuration and deterministic, pandas-only market, signal-confirmation, risk-budget, sizing, session, and order-price calculations. It has no MT5, filesystem, account, or presentation dependency.
- **Application** separates `src/application/use_cases/` from `src/application/ports/`. Use cases coordinate domain rules and define stage contracts; ports define the external capabilities those use cases require.
- **Infrastructure** (`src/infrastructure/`) implements MT5 market-data access, zone and account snapshots, native risk calculations, artifact persistence, broker execution, and execution-event ingestion. Adapters translate external schemas into application contracts; they do not decide signals or risk.
- **Presentation** (`src/presentation/`) owns user-facing CLI runners, report/view builders, and input/output formatting. CLI entry points compose application use cases with infrastructure adapters; presentation contains no strategy calculations or adapter implementation.

The v1 flow follows inward dependencies: presentation composes application and infrastructure; infrastructure implements application ports and may use application contracts; application coordinates domain policies; v1 domain policies depend on domain schemas and third-party calculation/schema libraries, not on config, helper, application, infrastructure, or presentation. Shared DataFrame schemas remain under `src/domain/schemas/` to match the active strategy contract. Position-state frame mapping is an application contract used by both replay input and the position use case, not by importing a concrete use case into infrastructure. The older `src/domain/ohlcv/` and generic tick schema remain outside that boundary, and `src/infrastructure/result_processing/` imports a removed strategy package; these are tracked in [the legacy DDD migration TODO](todo/ddd-legacy-migration.md).

## SOA stage contracts

```text
StrategyContext → SignalStage → SignalResult → OrderStage → OrderResult → PositionStage → PositionResult
       ↑                                                                                         │
       └──────────────────── SnapshotIngress appends the next immutable input snapshot ─────────┘
```

Signal, order, and position services have separate versioned contracts and ownership. Signal owns market/setup decisions; order owns sizing, protection, budget gates, and pending LIMIT preparation; position owns fills, closes, realized outcomes, and retry state. A stage reads only references carried by its input contract. `SnapshotIngress` is the explicit boundary that attaches later market/account/execution events to the prior `PositionResult` before the next signal cycle.

Large frames cross service boundaries as immutable `ArtifactReference` values containing path, SHA-256, schema, index, columns, and row count. Completed stage outputs use immutable manifests recording the result contract, named generated files, source files, exact predecessor manifest, and next stage's `latest.json` path. A per-stage latest pointer is replaced atomically and verifies the referenced manifest hash; order and position runners consume the latest pointer by default, while `--manifest` selects an explicit input. The default data root is project `data/strategy-v1/` and can be configured with `DLF_DATA_ROOT`. Domain functions operate on frames supplied by the application layer and emit only new result columns/artifacts. Runtime services may share one process; service boundaries and contracts do not imply separate deployments.

## Current implementation boundary

Python replay connects the three stages to a chronological sequence of immutable snapshots. The signal stage evaluates closed candles and ordered ticks for reversals and pullbacks. The order stage uses the snapshot's risk terms and calendar to evaluate LIMIT and close intents. The position stage applies supplied lifecycle events and sends realized outcomes forward through snapshot ingress. Replay provenance and results are exposed as manifests and Parquet artifacts. The [Runbook](../RUNBOOK.md) lists the snapshot contract and commands.

## Integration points

- Existing MT5 market-data adapters: `src/infrastructure/mt5/tick.py` and `src/infrastructure/mt5/ohlcv.py`.
- Shared market schemas: `src/domain/schemas/tick.py` and `src/domain/schemas/common/ohlcv.py`.
- V1 domain calculations/config: `src/domain/xau_usd/strategy_v1/`.
- V1 use cases/contracts: `src/application/use_cases/strategy_v1/`.
- V1 application ports: `src/application/ports/strategy_v1.py`.
- User-facing commands and views: `src/presentation/`.
- MT5 account/symbol/profit/margin risk adapter: `src/infrastructure/strategy_v1/mt5_risk_calculator.py`.
- Strategy specification: [TradingStrategy.v1.0.md](TradingStrategy.v1.0.md) and its signal, order, and position documents.
- Repeatable data/runtime commands: [RUNBOOK.md](../RUNBOOK.md).
