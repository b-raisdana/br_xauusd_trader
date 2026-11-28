# Presentation

This package exposes the implemented application use cases to users and formats their outputs. It contains command-line entry points and user-facing views; strategy rules stay in `domain/`, use-case coordination in `application/`, and adapter implementations in `infrastructure/`.

## Available commands

- `xauusd-generate-signals [--zones path.csv]` reads the configured zone CSV and reports the inclusive UTC date window. The full signal service is pending, so it does not yet write signal artifacts or a manifest.
- `xauusd-generate-orders [--manifest path]` consumes the latest signal manifest by default. Its application use case is pending.
- `xauusd-manage-position [--manifest path] [--data-dir path] [--format text|json]` runs position and order management from the latest order-stage manifest by default. It persists output Parquet artifacts and a position manifest; it does not submit broker orders.
- `xauusd-validate-config [--config path.json]` validates strategy v1 settings and prints their normalized JSON. `xauusd-strategy` remains as a combined compatibility CLI.

Install the project with `python -m pip install -e .` for the console scripts; the distribution includes `br_pre_commit`, which runtime DataFrame validation decorators need. From the repository root, source-tree commands need `PYTHONPATH` containing both `src` and the repository root. All manifests and artifacts default to `$DLF_DATA_ROOT/strategy-v1/` (project `data/strategy-v1/` by default). Completed-stage manifests record the consumed manifest, next-stage manifest path, result contract, input files, and named generated artifacts; `manifests/<stage>/latest.json` points to the latest archive. Position management prints the exact manifest consumed and all generated paths. Signal generation only parses zones and computes the requested range until its application service is implemented.
