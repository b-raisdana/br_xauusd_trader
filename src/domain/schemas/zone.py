from pandera import Field
from pandera import typing as pt

from domain.schemas.common.base_dataframe import MultiTimeframeTimeseries


class Zone(MultiTimeframeTimeseries):
    lower: pt.Series[float]
    upper: pt.Series[float]
    priority: pt.Series[str] = Field(isin=["high", "low", "normal"])
    enabled: pt.Series[bool]
