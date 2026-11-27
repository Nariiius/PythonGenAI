"""Price provider boundary and configured demo adapter."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from ..domain.money import parse_rate
from ..domain.types import PriceUnavailable


class PriceProvider:
    def get_buy_rate(self, timeout_seconds: float) -> str:  # pragma: no cover - interface
        raise NotImplementedError


class ConfiguredPriceProvider(PriceProvider):
    """A labeled demo rate with a deterministic outage switch."""

    def __init__(
        self,
        rate: Decimal | str,
        *,
        outage: bool | Callable[[], bool] = False,
    ):
        self.rate = parse_rate(str(rate))
        self._outage = outage

    def _is_outage(self) -> bool:
        return self._outage() if callable(self._outage) else bool(self._outage)

    def get_buy_rate(self, timeout_seconds: float) -> str:
        if timeout_seconds <= 0:
            raise PriceUnavailable()
        if self._is_outage():
            raise PriceUnavailable()
        return format(self.rate, ".2f")


class FakePriceProvider(PriceProvider):
    """Test adapter with an explicit failure switch and call counter."""

    def __init__(self, rate: str = "7768.00", *, failing: bool = False):
        self.rate = rate
        self.failing = failing
        self.calls = 0

    def get_buy_rate(self, timeout_seconds: float) -> str:
        self.calls += 1
        if self.failing:
            raise PriceUnavailable()
        return self.rate
