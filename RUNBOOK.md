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

## Execution boundaries

```powershell
xauusd-generate-signals --zones "$env:DLF_DATA_ROOT\ranges.csv"
xauusd-generate-orders --help
xauusd-manage-position
xauusd-validate-config --config strategy-v1.json
```

Install the project with `python -m pip install -e .` to expose the three stage runners and combined `xauusd-strategy`; the distribution includes `br_pre_commit`, required by runtime DataFrame validation decorators. The default data root is the project `data/` directory, configurable through `DLF_DATA_ROOT`; all strategy pipeline files go under `<data-root>/strategy-v1/`. To run from source at the repository root, set `$env:PYTHONPATH = "$PWD\src;$PWD"`, then use `python -m presentation.cli.generate_signals`, `python -m presentation.cli.generate_orders`, or `python -m presentation.cli.manage_position`.

Signal generation reads `ranges.csv` (default `$DLF_DATA_ROOT/ranges.csv`) and computes the inclusive UTC window from midnight on the first zone date through `23:59:59.999999` on the last zone date, including intervening dates. Pass `--zones path.csv` to select another file under the configured data root. The runner reports the zone path, active-zone count, and date window. Its full signal use case is still incomplete, so it does not yet write signal artifacts or a signal manifest.

Order generation accepts `--manifest path.json` or reads the latest signal manifest. Position management accepts the same override or reads the latest order manifest. Manifests are archived under `data/strategy-v1/manifests/<stage>/<UTC timestamp>-<id>.json`; each stage also atomically updates `data/strategy-v1/manifests/<stage>/latest.json`. A completed manifest records the consumed predecessor, next-stage manifest path, result contract, input files, and named output artifacts. Signal output names are `signals`, `state`, and `rejections`; position output names are `positions`, `realized_results`, and `state`. Position artifacts are written under `data/strategy-v1/artifacts/position_management/<run_id>/`. On success, the runner prints the consumed manifest, every generated file name and path, the new manifest path, its latest pointer, and the next stage's manifest path; JSON output includes these paths with the result. `xauusd-validate-config [--config path.json]` validates config or prints defaults. Position management does not submit broker orders. Snapshot ingress, signal/order use cases, and full replay remain incomplete. Native compilation requires MetaEditor and the platform Trade include; Python commands do not establish native compilation.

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
