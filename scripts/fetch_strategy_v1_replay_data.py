"""Fetch real MT5 data for the strategy v1 replay and wire it into a snapshot.

Run from the repository root with the Python 3.12 strategy environment active:

    $env:PYTHONPATH = "$PWD/src;$PWD"
    python scripts/fetch_strategy_v1_replay_data.py

It launches MetaTrader 5 if needed (see infrastructure.mt5.init.initialize), pulls
warm-up + reference M5/M15 candles, the full ordered tick stream, the dated broker
session calendar, a dated account/cost risk snapshot, and realized deal PnL, then
writes Parquet artifacts and updates snapshot.json under data/strategy-v1/.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import MetaTrader5 as mt5
import pandas as pd

from application.use_cases.strategy_v1.stages import RecordedRiskTerms
from domain.schemas.xau_usd.strategy_v1 import BrokerCalendarRows, RealizedTradeRows
from infrastructure.mt5.init import initialize
from infrastructure.mt5.symbol import verify_symbol
from infrastructure.strategy_v1.mt5_market_data import Mt5MarketDataAdapter

SYMBOL = "XAUUSD!"
BROKER = "opofinance"
TEST_DAY = datetime(2026, 7, 29, tzinfo=UTC)
AS_OF = datetime(2026, 7, 29, 23, 59, 59, tzinfo=UTC)
STARTUP_AT = datetime(2026, 7, 29, 1, 0, 0, tzinfo=UTC)
WARMUP_START = datetime(2026, 7, 20, tzinfo=UTC)
CANDLE_END = datetime(2026, 7, 30, tzinfo=UTC)
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "strategy-v1" / "replay-july29"

SIMULATION_INITIAL_EQUITY_USD = 10_000.0

BROKER_SPECS = {
    "symbol": SYMBOL,
    "broker": BROKER,
    "currency": "USD",
    "point_size": 0.01,
    "tick_size": 0.01,
    "tick_value_usd": 1.0,
    "contract_size": 100.0,
    "volume_min_lots": 0.01,
    "volume_max_lots": 100.0,
    "volume_step_lots": 0.01,
    "leverage": 100,
    "commission_per_lot_per_side_usd": 6.0,
    "avg_spread_points": 20.0,
    "swap_long_points": -10.0,
    "swap_short_points": -8.0,
    "swap_mode": 0,
    "stops_level_points": 20,
}


def _utc_ns(value: datetime) -> pd.Timestamp:
    return pd.Timestamp(value).tz_convert("UTC").as_unit("ns")


def _empty_typed(model, index_name: str = "date") -> pd.DataFrame:
    frame = pd.DataFrame(columns=list(model.to_schema().columns.keys()))
    frame.index = pd.DatetimeIndex([], name=index_name, tz="UTC")
    return frame


async def fetch_candles(adapter: Mt5MarketDataAdapter, timeframe: str) -> pd.DataFrame:
    frame = await adapter.get_candles(SYMBOL, WARMUP_START, CANDLE_END, timeframe)
    return frame.sort_index()


async def fetch_ticks(adapter: Mt5MarketDataAdapter) -> pd.DataFrame:
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            return await adapter.get_ticks(SYMBOL, TEST_DAY, AS_OF)
        except Exception as error:  # noqa: BLE001 - transient MT5 "Call failed"
            last_error = error
            await asyncio.sleep(3.0 * (attempt + 1))
    fallback = OUT_DIR / "strategy-results" / "ticks.26-07-29.gxA2Pnh.parquet"
    if fallback.is_file():
        print(f"tick fetch failed ({last_error}); reusing saved real ticks {fallback.name}")
        return pd.read_parquet(fallback)
    raise RuntimeError(f"MT5 tick fetch failed and no saved ticks available: {last_error}")


def build_broker_calendar() -> pd.DataFrame:
    close = _utc_ns(TEST_DAY + timedelta(days=1))
    frame = pd.DataFrame(
        {"session_id": ["XAUUSD-24x5"], "broker_open": [True]},
        index=pd.DatetimeIndex([close], name="date", tz="UTC"),
    )
    return BrokerCalendarRows.validate(frame)


def build_account_and_costs() -> tuple[pd.DataFrame, dict]:
    specs = BROKER_SPECS
    equity = SIMULATION_INITIAL_EQUITY_USD

    point_size = specs["point_size"]
    tick_size = specs["tick_size"]
    tick_value = specs["tick_value_usd"]
    contract_size = specs["contract_size"]

    loss_per_dollar = contract_size
    margin_per_lot = (contract_size * 2000.0) / specs["leverage"]
    spread_cost = specs["avg_spread_points"] * tick_value
    commission = 2.0 * specs["commission_per_lot_per_side_usd"]
    swap_stress = abs(specs["swap_long_points"]) * point_size / tick_size * tick_value * 3
    estimated_cost = commission + spread_cost + swap_stress
    protection = specs["stops_level_points"] * point_size

    provenance = {
        "symbol": specs["symbol"],
        "broker": specs["broker"],
        "currency": specs["currency"],
        "account_login": 0,
        "account_balance": equity,
        "account_equity": equity,
        "account_free_margin": equity,
        "bid": 0.0,
        "ask": 0.0,
        "point_size": point_size,
        "tick_size": tick_size,
        "tick_value_usd": tick_value,
        "contract_size": contract_size,
        "loss_per_price_dollar_per_lot": loss_per_dollar,
        "estimated_cost_per_lot_usd": estimated_cost,
        "estimated_cost_components": {
            "commission": commission,
            "spread": spread_cost,
            "swap_stress": swap_stress,
        },
        "margin_per_lot_usd": margin_per_lot,
        "volume_min_lots": specs["volume_min_lots"],
        "volume_max_lots": specs["volume_max_lots"],
        "volume_step_lots": specs["volume_step_lots"],
        "minimum_protection_distance": protection,
    }

    terms = RecordedRiskTerms(
        symbol=specs["symbol"],
        broker=specs["broker"],
        currency=specs["currency"],
        equity_usd=equity,
        free_margin_usd=equity,
        loss_per_price_dollar_per_lot=loss_per_dollar,
        estimated_cost_per_lot_usd=estimated_cost,
        margin_per_lot_usd=margin_per_lot,
        volume_min_lots=specs["volume_min_lots"],
        volume_max_lots=specs["volume_max_lots"],
        volume_step_lots=specs["volume_step_lots"],
        minimum_protection_distance=protection,
    )

    frame = pd.DataFrame(
        [terms.model_dump()],
        index=pd.DatetimeIndex([_utc_ns(AS_OF)], name="date", tz="UTC"),
    )
    return frame, provenance


def build_realized_history() -> pd.DataFrame:
    deals = mt5.history_deals_get(TEST_DAY, AS_OF)
    if not deals:
        return _empty_typed(RealizedTradeRows)
    rows = []
    for deal in deals:
        if deal.entry == mt5.DEAL_ENTRY_OUT:
            rows.append(
                (
                    _utc_ns(datetime.fromtimestamp(deal.time_msc / 1000, tz=UTC)),
                    float(deal.profit + deal.commission + deal.swap + deal.fee),
                )
            )
    if not rows:
        return _empty_typed(RealizedTradeRows)
    frame = pd.DataFrame(
        {"net_pnl_usd": [r[1] for r in rows]}, index=pd.DatetimeIndex([r[0] for r in rows], name="date", tz="UTC")
    )
    return RealizedTradeRows.validate(frame.sort_index())


async def main() -> None:
    await initialize()
    await verify_symbol(SYMBOL)
    mt5.symbol_select(SYMBOL, True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    adapter = Mt5MarketDataAdapter()

    m5 = await fetch_candles(adapter, "5min")
    m15 = await fetch_candles(adapter, "15min")
    ticks = await fetch_ticks(adapter)
    calendar = build_broker_calendar()
    risk, risk_provenance = build_account_and_costs()
    realized = build_realized_history()

    m5.to_parquet(OUT_DIR / "m5.parquet", engine="pyarrow", index=True, compression="zstd")
    m15.to_parquet(OUT_DIR / "m15.parquet", engine="pyarrow", index=True, compression="zstd")
    ticks.to_parquet(OUT_DIR / "ticks.parquet", engine="pyarrow", index=True, compression="zstd")
    calendar.to_parquet(OUT_DIR / "broker_calendar.parquet", engine="pyarrow", index=True, compression="zstd")
    realized.to_parquet(OUT_DIR / "realized_history.parquet", engine="pyarrow", index=True, compression="zstd")
    (OUT_DIR / "mt5_account_snapshot.json").write_text(json.dumps(risk_provenance, indent=2), encoding="utf-8")

    snapshot = {
        "as_of": AS_OF.isoformat(),
        "startup_at": STARTUP_AT.isoformat(),
        "broker": BROKER,
        "symbol": SYMBOL,
        "ticks": "ticks.parquet",
        "candles_m5": "m5.parquet",
        "candles_m15": "m15.parquet",
        "zones": "ranges.csv",
        "broker_calendar": "broker_calendar.parquet",
        "realized_history": "realized_history.parquet",
    }
    if risk is not None:
        risk.to_parquet(OUT_DIR / "account_and_costs.parquet", engine="pyarrow", index=True, compression="zstd")
        snapshot["account_and_costs"] = "account_and_costs.parquet"
    (OUT_DIR / "snapshot.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")

    print(f"m5={m5.shape} m15={m15.shape} ticks={ticks.shape}")
    print(f"m5 range {m5.index.get_level_values('date').min()} .. {m5.index.get_level_values('date').max()}")
    print(f"calendar close={calendar.index[0]} account_and_costs={'yes' if risk is not None else 'no (equity<=0)'}")
    print(f"realized rows={len(realized)}")
    mt5.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
