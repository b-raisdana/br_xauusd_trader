# Development runbook

Run commands from the repository root in PowerShell. Use Windows Python ≥3.12: dependencies include MetaTrader5. `py -0p` lists installed interpreters; the Windows Store `python` alias may be unusable. Activate the selected environment before hooks/tests.

## Setup

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
git submodule update --init br_pre_commit
```

Python 3.14 is the locally detected tool environment; dependency resolution for a fresh environment must still succeed. Dependencies are authoritative in `pyproject.toml`; no lockfile guarantees reproduction. Keep secrets in ignored local environment files; path defaults and overrides live in `src/config/config.py`. Initialization may write local logs/caches.

## Discover and validate

Choose the smallest relevant tier before running commands; this list is a command reference, not a requirement to run every command after each edit.

| Change | First check | Boundary check |
| --- | --- | --- |
| Navigation, skills, repository tools | Repository checker and isolated `scripts/tests` | Changed-file hooks; inspect mirror equality without staging |
| Python behavior | Affected test file, usually `-m unit -n 0` | Unit gate and changed-file hooks |
| Compiled replay or report backend | Deterministic helper tests | Relevant marked integration tests; full suite at a major boundary |
| EA or execution parity | Source-linked regression and input provenance | Native compile/tester and first-difference evidence |

```powershell
rg --files src tests
rg -n 'ReplayConfig' src/application tests
python scripts/check_repository.py
python -m pytest -m unit
python -m pytest tests/test_batch_execution_replay.py
python -m pytest
python -m ruff check src scripts tests
python -m ruff format --check src scripts tests
python -m mypy src scripts tests
python -m pre_commit run --files <changed-files>
```

Replace `<changed-files>` with explicit paths. For shared-configuration changes run `python -m pre_commit run --all-files`; inspect automatic fixes and preserve unrelated work. Hooks may need to fetch pinned environments. The incremental ratchet uses staged changes and its baseline; do not regenerate the baseline to conceal regressions. Protected-branch commits require existing Git policy.

Pytest markers and xdist defaults are in `pyproject.toml`. Unmarked tests default to unit; compiled Numba/Vectorbt or end-to-end tests use integration and slow markers. `-n 0` overrides xdist for diagnosis or constrained hosts. Unit selection still imports `tests/conftest.py` and needs application dependencies. Full strategy tests are unnecessary for documentation-only changes; report checks actually executed.

The repository checker uses only the standard library, checks navigation links, package paths, skill mirrors and workflow alignment, and does not initialize MT5. Its isolated regression tests run with `python -m unittest discover -s scripts/tests`.

## Strategy v1 replay

From the repository root, activate the Python 3.12 strategy environment and set `$env:PYTHONPATH = "$PWD\src;$PWD"` for source execution. Alternatively install the project with `python -m pip install -e .` and use `xauusd-strategy` in place of `python -m presentation.cli.strategy_v1`.

### Prepare daily MT5 inputs for signal checks

Use the shared pandas environment and a configured, logged-in MT5 terminal. This read-only command fetches only dates with enabled zones in the selected range. Candles cover the full UTC day; M5 also includes the latest 27 completed bars before that day. `ticks.parquet` contains only ticks inside `[08:00 Europe/London, 17:00 America/New_York)`; both tick files store `in_trade_window`, `trade_window_start_utc`, and `trade_window_end_utc`. `ticks_full_day.parquet` retains every fetched daily tick, so its boolean distinguishes ticks inside and outside the window. The date-specific window is converted to UTC with IANA timezone rules. No orders are sent.

```powershell
& C:\Code\venv-shared-pandas\Scripts\Activate.ps1
$env:PYTHONPATH = "$PWD\src;$PWD"
$env:DLF_DATA_ROOT = "$PWD\data"
python scripts/fetch_strategy_v1_signal_inputs.py --start-date 2026-07-29 --end-date 2026-08-28 --zones strategy-v1/replay-july29/ranges.csv --warmup-m5-candles 27
```

The output defaults to `data/strategy-v1/signal-inputs-20260729-20260828/`, with one `daily/YYYY-MM-DD/` directory per active zone date containing both tick files, full-day `m5.parquet` and `m15.parquet`, and `snapshot.json`. The command prints each output path immediately after writing it, then prints the complete path list when fetching finishes. To run the first signal check for one date after fetching:

```powershell
$root = "$env:DLF_DATA_ROOT\strategy-v1\signal-inputs-20260729-20260828"
$day = "2026-07-29"
$run = "$env:DLF_DATA_ROOT\strategy-v1-signals-$day"
python -m presentation.cli.strategy_v1 bootstrap --data-dir $run "$root\daily\$day\snapshot.json"
python -m presentation.cli.strategy_v1 generate-signals --data-dir $run
```

The fetch command requires Python MT5 terminal connectivity and historical data access; it does not prove EA parity. Verify the printed per-day counts and window, then inspect generated signal artifacts before proceeding to order-stage checks.

```powershell
python -m pytest -q -n 0 tests/test_strategy_v1_candidates.py tests/test_strategy_v1_replay.py
python -m presentation.cli.strategy_v1 replay data/replay/initial.json data/replay/next.json
```

Replay processes one or more snapshot descriptors in strictly increasing UTC `as_of` order. Supply `startup_at` in the first descriptor. Each snapshot provides `symbol`, `broker`, cumulative ordered `ticks`, separate `candles_m5` and `candles_m15` Parquet paths with UTC nanosecond open times and indicator warm-up, and a `zones` CSV path. Use optional `config` for nondefault strategy settings and keep it fixed throughout the run. Paths are relative to the descriptor or absolute under `DLF_DATA_ROOT` (default `data/`). Preserve duplicate tick timestamps and source row order.

For order and position evaluation, supply these Parquet inputs as applicable:

| Descriptor field | Content |
| --- | --- |
| `account_and_costs` | One `RecordedRiskTerms` row indexed at `as_of`, with USD equity, free margin, recorded per-lot risk/cost/margin, size bounds, and protection distance. |
| `broker_calendar` | One UTC ns `date` row for the applicable market close with `session_id` and `broker_open`. |
| `execution_events` | Up to one recorded or explicitly simulated lifecycle event per snapshot, in `StrategyExecutionEvents` format. Events supply submission, rejection, fill and net PnL inputs. A LIMIT rejection must carry the original intent's signal ID in the optional event column `intent_signal_id`. |
| `execution_events_mode` | Optional descriptor value, `recorded` or `simulated`, identifying the source class of `execution_events`; provenance uses `unspecified` when omitted. |
| `reference_execution_events` | Optional independent MT5 trace for this snapshot, using the same `StrategyExecutionEvents` schema and event timestamp. Replay compares ordered rows and fields against `execution_events` and records per-snapshot differences in provenance. |
| `realized_history` | First snapshot only. Supply UTC ns `date` and `net_pnl_usd` with earlier outcomes, or a typed empty history when there are no prior trades. If already in a loss streak, also supply `consecutive_budget_basis_usd` from the last reset. |

Replay writes all stage manifests, including source hashes, decisions and exact output paths, under `data/strategy-v1/` by default. It also writes `data/strategy-v1/replay-provenance/<replay_id>.json` with per-snapshot decision/execution records and artifact references, source hashes, strategy configuration, cost assumptions, and event-level reference-trace comparison results. `reference_execution_events` compares lifecycle event rows; it does not compare signal/order decisions with EA output or establish full MT5 parity. The CLI reports unique signals by arrival cycle, order intents, realized trades, net PnL and provenance path. It evaluates snapshots and consumes supplied execution events. A single end-of-day snapshot can generate historical signals but evaluates orders only at that snapshot time. To evaluate more instants, supply chronological snapshots at those instants. For live or native parity evidence, use MetaEditor and matched market, broker and event traces.

Generated Parquet artifact filenames use a UTC timestamp to millisecond precision, the schema type/version (for example, `signal-decisions.1`), and seven random alphanumeric characters; manifests and artifact references retain the full path and SHA-256. Existing artifact files are not renamed.

To inspect stages individually, run `xauusd-strategy bootstrap data/replay/initial.json`, then `xauusd-generate-signals`, `xauusd-generate-orders`, and `xauusd-manage-position --format json`. Each stage defaults to the relevant predecessor pointer. Use `--manifest` for a specific archived predecessor and `--data-dir` consistently on all commands to isolate output. `xauusd-validate-config [--config path.json]` validates settings independently.

## Search and skills

`.ignore` narrows default ripgrep discovery around archives, mirrored skills and machine state; it does not change Git ownership or test collection. Search retained references explicitly, e.g. `rg -n 'ExecutionReplay' archive_not_used_trash`. IDE indexes may need local exclusions; no global/editor settings are changed.

Shared skill authoring starts in `.agents/skills/`. Other agent directories are discovery mirrors, retained for compatibility. Stage canonical skill changes only when authorized; the sync hook propagates staged intent and refuses conflicting edits. Without staging, update matching mirrors together and run the read-only repository checker. Do not invoke sync mutation merely to inspect consistency.

`[tool.br_pre_commit.sync_skills]` in `pyproject.toml` selects physical mirror destinations: `agents`, `claude`, `kiro`. `github-git-commit = false` disables the legacy GitHub-only commit-skill slot. Copilot, Kilo and Devin use `.agents/skills/` directly, so their deleted mirror paths must stay outside sync's staged-deletion classifier; otherwise removing a duplicate could delete the shared skill everywhere. This configuration requires the accompanying `br_pre_commit` changes; preserve both repositories' diffs together until explicitly authorized to commit.

| Platform | Project skill location | Discovery evidence checked 2026-10-18 |
| --- | --- | --- |
| Copilot | `.agents/skills/` | [GitHub locations](https://docs.github.com/en/copilot/concepts/agents/about-agent-skills) |
| Kilo | `.agents/skills/` | [Default compatibility discovery](https://kilo.ai/docs/customize/skills) |
| Devin | `.agents/skills/` | [Recommended shared location](https://docs.devin.ai/product-guides/skills) |
| Claude | `.claude/skills/` mirror | [Documented project location](https://code.claude.com/docs/en/skills) |
| Kiro | `.kiro/skills/` mirror | [Documented workspace location](https://kiro.dev/docs/skills/) |

Keep the repository checker and its isolated tests in the local preflight/CI path. The hook wrapper rejects unregistered hook IDs under the current error policy; adding new local hook IDs requires a matching wrapper classification change, not a policy bypass.
