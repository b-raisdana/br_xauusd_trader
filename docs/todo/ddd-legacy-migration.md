# Legacy DDD migration

Bring the non-v1 source tree into the documented inward dependency direction without changing market behavior. Preserve existing entry points until callers are migrated.

## Remaining work

- Remove runtime `config` and cross-layer `helper` dependencies from `src/domain/ohlcv/` and `src/domain/schemas/tick.py`; pass timeframe, symbol and broker settings through explicit inputs or application adapters.
- Trace and replace or retire `src/infrastructure/result_processing/` imports from the removed `application.xauusd_trading_strategy_1_vector` package. Keep any still-used result formats behind application contracts and infrastructure adapters.
- Review all remaining `src/domain/` imports and confirm they target domain contracts or third-party libraries only; review `src/application/` for infrastructure/presentation imports and `src/infrastructure/` for presentation or concrete-use-case imports.

## Acceptance

- A static import review finds no dependency from domain to config, helper, application, infrastructure or presentation; no dependency from application to infrastructure or presentation; and no dependency from infrastructure to presentation or concrete use-case implementations.
- Existing active callers retain equivalent schemas, defaults, output artifacts and trading calculations; focused regression checks pass for every migrated boundary.
- `docs/ARCHITECTURE.md` describes only the verified as-is boundaries and links to any remaining migration work.
