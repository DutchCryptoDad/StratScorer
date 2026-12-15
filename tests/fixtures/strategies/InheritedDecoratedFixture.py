from pandas import DataFrame

from freqtrade.strategy import informative

from BaseFixtureStrategy import BaseFixtureStrategy


class InheritedDecoratedFixture(BaseFixtureStrategy):
    can_short = True

    @informative("1h")
    def informative_hourly(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        return dataframe
