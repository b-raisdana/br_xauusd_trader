# Strategy v1 implementation

Implement the active signal, order, and position specifications as DDD domain policies behind separate SOA stage contracts. Do not copy prior implementation behavior. Keep calculations vectorized, validate DataFrames with Pandera, and move large frames through immutable artifact references.

## Resume status

- **Resumed on 2026-11-11 for full v1 implementation.** The strategy remains incomplete and is not approved for live use.
- Completed foundation: v1 config/contracts, artifact store, MT5 and zone adapters, UTC-nanosecond input checks, Pandera schemas, closed-candle filtering, M15 trend, RSI/DEMA MACD confirmation, unique zone membership, two-sided reversal invalidation, risk budget/cost/sizing functions, order-price rules, MT5 risk calculator, position lifecycle core/service, and 61 passing tests.
- Real-data check: 2026-07-29 MT5 M5/M15 candles and local OPO ticks/zones were inspected; 1,472 Bid-derived OHLC fields matched exactly. Domain indicator output was run on the 276 M5 / 92 M15 candles.
- Use the project environment `C:\Code\venv-shared-pandas` (Python 3.12.8, pandas 3.0.5, Pandera 0.32.1, pandas-ta 0.4.71b0) for subsequent verification; the global Python 3.14 install is not the target environment.
- `pandas-ta` DEMA reports 251 ready signal rows on the one-day MT5 sample; the fresh manual prototype reported 210 because seeding differs. This is not an accepted MT5 parity result.
- The saved tick artifact has 1,512 repeated precise timestamps with differing quotes; preserve source row order for same-time events. The currently inspected saved candle artifact contains M15 only, so no full M5 replay was claimed.
- Public OPO instrument/account cost information was inspected, but it does not establish this account's historical commission/swap/fee/slippage. The cost model and order sizing remain unapproved.
- Tests tied to the removed pre-v1 package were deleted at the Leader's request; active tests under `tests/` cover current v1 foundations and the shared MT5 tick schema.

## Python replay

- **DONE**: Wire signal, order and position services to stage CLI commands. Archive source hashes and artifacts with predecessor links. Run recorded snapshot streams in chronological order and aggregate signal, intent, trade and net PnL totals.
- **DONE**: Evaluate tick and closed-candle signal windows, fixed LIMIT prices, risk terms, calendar cutoffs, and position state from recorded events. Carry realized PnL, outstanding order intent and consumed signal IDs across replay snapshots.
- **DONE**: Cover UTC signal startup, stable ordering of duplicate-time quotes, the exclusive pullback return deadline, and the reversal exit-before-MACD rule with deterministic tests.
- **DONE**: Verify that reverse entry waits for close confirmation and fresh risk. Block replacement LIMITs while a submission is unresolved. Track a late acceptance until broker cancellation is confirmed and accept a correlated rejection as resolution.
- Supply a matched historic dataset with warm-up, reference M5/M15, all ticks in their stored order, validated calendar and dated broker risk/cost inputs. Evaluate at the decision and execution times, then compare the artifacts against a reference trace. Keep any simulated events and assumptions in the replay provenance.
- Automate audited acquisition of broker symbol sessions, historical risk terms and execution events. Verify symbol stop/freeze distances, USD native profit/margin, and realized fees against account traces.

## MT5 parity

- Compile the EA in MetaEditor and compare the Python/EA output after each matched event. Report the first difference and use matched indicator warm-up and seed. Passing Python checks does not establish MT5 parity or live readiness.
