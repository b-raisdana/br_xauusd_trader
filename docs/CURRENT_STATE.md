# Current state

## Active objective

Implement `docs/TradingStrategy.v1.0.md` as three DDD/SOA services: signal, order, and position. Treat the active specifications and current Leader clarifications as authority; prior implementations and their tests are references only.

## Implemented

- V1 domain config validates M15 trend, RSI, Zero Lag MACD, breakout, zone, entry, session, and position parameters.
- Domain functions filter closed M5/M15 candles at the inclusive close-time boundary, calculate M15 trend, RSI/DEMA MACD confirmations, and unique zone membership; stable DataFrames use UTC nanosecond Pandera schemas and `@pandera_validate`.
- The main strategy document consolidates answered task questions, including two-sided reversal cancellation at strictly more than $1 outside the zone and confirmed opposite-signal close behavior.
- Order-domain functions now calculate DST-aware session SL distance, nearest-zone/fallback TP and fixed LIMIT-band readiness. Risk-domain functions calculate 24-hour net-loss budget, fixed-budget consecutive-loss consumption, OPO-based cost stress, and volume/margin/budget gates.
- An MT5 risk adapter and immutable risk snapshot model call native `OrderCalcProfit`/`OrderCalcMargin` and expose account/symbol metadata without leaking account identifiers.
- `docs/TradingStrategy.v1.0.md` consolidates Leader-confirmed rules from the task; signal, order, and position documents retain detailed algorithms.
- Application contracts use immutable, versioned stage results and content-addressed artifact references. Stage and snapshot-ingress protocols enforce one input and one output.
- The v1 replay adapter and position use case share a position-state frame contract; infrastructure no longer imports the concrete position use case. Tick identity defaults are supplied by the MT5 adapter, not read from runtime config inside the domain schema.
- The Python services read immutable market, risk, calendar and execution artifacts. Signal generation produces reversal/pullback candidates for replay, order generation records LIMIT/close intents and risk decisions, and position management consumes execution events and records net PnL. Snapshot ingress chains multiple recorded snapshots. The replay CLI archives manifests and reports aggregate counts and net PnL.
- The replay CLI now writes a separate provenance JSON per run with snapshot decision/execution records and artifact references, input hashes, configuration, and spread/slippage cost assumptions. Optional `reference_execution_events` are compared row-by-row and field-by-field; signal/order decisions are not compared to EA output, so this is not full parity evidence.
- The strategy documents now define new-entry hours as 08:00 London local through 17:00 New York local, with date-specific IANA timezone conversion and half-open UTC boundaries. Order-stage enforcement is not implemented yet. Signal indicator defaults and the observed 27-M5-close readiness minimum are documented separately from EA seed parity.
- Risk ownership is documented in [TradingStrategy.Orders.v1.0.md](TradingStrategy.Orders.v1.0.md): order generation owns sizing/budget gates; position management records net realized PnL for the next order cycle.

## Verified data

- `scripts/fetch_strategy_v1_signal_inputs.py` prepares one directory per enabled-zone date in a requested range, with full-UTC-day M5/M15 candles, the latest 27 completed prior M5 bars, session-window ticks for signal replay, and full-day ticks marked by `in_trade_window`. The run command and first-day signal check are in `RUNBOOK.md`; live MT5 fetching has not been run in this environment.

For 2026-07-29, local `strategy-results/ticks.26-07-29.gxA2Pnh.parquet` contains 902,975 XAUUSD! / opofinance ticks from 01:00:00.729Z through 23:59:58.639Z. `ranges.csv` contains 12 normal zones for that date. The earlier MT5 read returned 276 M5 and 92 M15 candles; every Bid-derived OHLC field matched the local ticks exactly (1,472 of 1,472 fields; maximum delta 0). The v1 market calculations ran on those UTC ns MT5 frames: 90 eligible M15 rows (UP 43 / DOWN 35 / NONE 12), RSI ready on 262 M5 rows, and `pandas-ta` DEMA signal ready on 251 M5 rows. DEMA readiness differs from the fresh manual prototype because `pandas-ta` seeds EMA internally; matched-history Python/EA parity remains open. The saved candle artifact currently inspected contains M15 only, and the tick artifact has 1,512 repeated precise timestamps with differing quotes; the candidate replay must preserve their stored order. This snapshot alone cannot validate the full M5 signal lifecycle. The data is one broker-day and does not establish profitability.

## Verification

- `C:\Code\venv-shared-pandas` Python 3.12.8, pandas 3.0.5, Pandera 0.32.1, and pandas-ta 0.4.71b0 were used for final focused checks.
- Before the replay work, `python -m pytest -q -n0 tests` reported 61 passing tests, including closed-candle boundaries, two-sided reversal invalidation and MACD precedence, indicator thresholds, order-price rules, net-loss budgets, cost estimates, risk sizing, MT5 adapter contracts, position lifecycle/service, and existing market/zone/artifact checks.
- The three-stage review passed all 72 Python tests and scoped pre-commit. Regressions cover the UTC trend reset, same-time tick order, unresolved and late LIMIT responses, close retry, and reverse entry after a confirmed close and fresh risk. The recorded replay fixture accumulates $3.50 net PnL after supplied charges. See `logs/agentic/strategy-v1-three-stage-pytest.log`.
- A separate smoke replay consumed all 902,975 archive ticks on 2026-07-29, in stored order, with 276 M5 and 92 M15 Bid bars reconstructed from those ticks. It produced 51 reversal signals (7 buys, 44 sells). The single end-of-day order evaluation had no active signal. This run used same-day warm-up only and supplied no broker risk/calendar or execution trace. See `logs/agentic/strategy-v1-three-stage-july29.log`.
- Tests for the absent `application.xauusd_trading_strategy_1_vector` package were deleted at the Leader's request; they did not run against the active checkout and were not used as v1 specifications.
- Ruff, formatting, and all hooks in `python -m pre_commit run --files <task files>` pass, including pytest-fast, ratchet, Pandera decorator checks, and forbidden-`object` annotation checks. A diagnostic `--all-files` run also exposed pre-existing repo-wide line-ending normalization and forbidden `object` annotations in untouched `duckdb_cache.py` and `domain/ohlcv/ohlcv.py`; hook-only edits to unrelated files were reverted.
- The real MT5 check on Python 3.12 returned 276 M5 / 92 M15 rows, 262 ready RSI values and 251 ready DEMA signal values; all indexes were UTC nanoseconds.

## Open work

Full acceptance requires reference M5/M15 data with warm-up, time-aligned broker calendars and account/risk values, a complete trace of execution events, order-stage session-window enforcement, and comparison of signal/order decisions with EA output. The earlier native MT5 check returned `No IPC connection`. Native profit and margin, matched-history indicator parity, EA lifecycle parity, and live acceptance remain open. See [the strategy implementation tracker](todo/strategy-implementation.md), and the separate [Plotly stage-visualization TODO](todo/strategy-v1-plotly-stage-visualization.md). Non-v1 legacy layering work is tracked in [the DDD migration TODO](todo/ddd-legacy-migration.md).
