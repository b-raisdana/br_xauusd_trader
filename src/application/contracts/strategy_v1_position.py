from datetime import datetime

import pandas as pd

from br_pre_commit import pandera_validate
from domain.schemas.xau_usd.strategy_v1 import PositionStateRows
from domain.xau_usd.strategy_v1 import PositionState
from helper.importer import pt



@pandera_validate
def position_state_frame(
    state: PositionState,
    as_of: datetime,
) -> pt.DataFrame[PositionStateRows]:
    index = pd.DatetimeIndex([pd.Timestamp(as_of)]).astype("datetime64[ns, UTC]")
    index.name = "date"
    frame = pd.DataFrame([state.model_dump(mode="json")], index=index)
    for column in (
        "entry_reference",
        "fill_price",
        "volume_lots",
        "stop_loss",
        "take_profit",
        "last_realized_net_pnl_usd",
    ):
        frame[column] = frame[column].astype("float64")
    frame["close_retry_count"] = frame["close_retry_count"].astype("int64")
    return frame
