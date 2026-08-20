"""Explicit allow-list registry for selectable strategies."""

from dataclasses import dataclass
import re
from typing import Callable, Dict, Sequence, Tuple

from .base import SelectionStrategy


StrategyFactory = Callable[[], SelectionStrategy]
_VALID_ID = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class StrategyDescriptor:
    strategy_id: str
    display_name: str
    description: str
    aliases: Tuple[str, ...]


class StrategyRegistry:
    def __init__(self) -> None:
        self._factories: Dict[str, StrategyFactory] = {}
        self._canonical_by_key: Dict[str, str] = {}
        self._descriptors: Dict[str, StrategyDescriptor] = {}

    def register(
        self,
        factory: StrategyFactory,
        aliases: Sequence[str] = (),
    ) -> None:
        strategy = factory()
        keys = (strategy.strategy_id,) + tuple(aliases)
        for key in keys:
            if not _VALID_ID.fullmatch(key):
                raise ValueError("invalid strategy id or alias: {}".format(key))
            if key in self._canonical_by_key:
                raise ValueError("strategy id or alias already registered: {}".format(key))
        self._factories[strategy.strategy_id] = factory
        for key in keys:
            self._canonical_by_key[key] = strategy.strategy_id
        self._descriptors[strategy.strategy_id] = StrategyDescriptor(
            strategy_id=strategy.strategy_id,
            display_name=strategy.display_name,
            description=strategy.description,
            aliases=tuple(aliases),
        )

    def create(self, strategy_id: str) -> SelectionStrategy:
        canonical = self._canonical_by_key.get(strategy_id)
        if canonical is None:
            available = ", ".join(self.strategy_ids())
            raise ValueError(
                "unknown strategy '{}'; available strategies: {}".format(
                    strategy_id, available
                )
            )
        return self._factories[canonical]()

    def canonical_id(self, strategy_id: str) -> str:
        canonical = self._canonical_by_key.get(strategy_id)
        if canonical is None:
            self.create(strategy_id)
            raise AssertionError("unreachable")
        return canonical

    def descriptors(self) -> Tuple[StrategyDescriptor, ...]:
        return tuple(self._descriptors[key] for key in sorted(self._descriptors))

    def strategy_ids(self) -> Tuple[str, ...]:
        return tuple(sorted(self._descriptors))


def build_builtin_registry() -> StrategyRegistry:
    from .momentum import CrossSectionalMomentumStrategy
    from .pv5 import CSI500PV5Strategy

    registry = StrategyRegistry()
    registry.register(
        CrossSectionalMomentumStrategy,
        aliases=("classic_momentum", "momentum"),
    )
    registry.register(CSI500PV5Strategy, aliases=("pv5",))
    return registry
