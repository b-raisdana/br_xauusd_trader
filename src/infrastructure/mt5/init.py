import asyncio
from typing import Any

import MetaTrader5 as mt5
from async_lru import alru_cache
from br_py_log_n_profile import log_exception

from config import app_config

_DEFAULT_TIMEOUT_MS = 60_000


@alru_cache
async def initialize():
    if await asyncio.to_thread(mt5.terminal_info) is not None:
        return

    exe_path = app_config.mt5_exe_path or str(app_config.root_path / "mt5" / "terminal64.exe")
    timeout = app_config.mt5_init_timeout or _DEFAULT_TIMEOUT_MS
    portable = app_config.mt5_is_portable

    credentials: dict[str, Any] = {}
    if app_config.default_broker_login:
        credentials["login"] = app_config.default_broker_login
        if app_config.default_broker_password:
            credentials["password"] = app_config.default_broker_password
        if app_config.default_broker_server:
            credentials["server"] = app_config.default_broker_server

    connected = await asyncio.to_thread(
        mt5.initialize,
        exe_path,
        timeout=timeout,
        portable=portable,
        **credentials,
    )
    if not connected:
        code, message = mt5.last_error()
        log_exception(f"MT5 initialization failed ({code}: {message})", RuntimeError)
