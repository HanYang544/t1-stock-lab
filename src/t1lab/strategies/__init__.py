"""Selectable signal strategies and their explicit registry."""

from .base import (
    PointInTimeResearchView,
    SelectionStrategy,
    StrategyContext,
    StrategyQualityIssue,
    StrategyRequirements,
    StrategyResult,
    validate_strategy_result,
)
from .config import StrategySelection, resolve_strategy_selection
from .momentum import CrossSectionalMomentumStrategy, build_momentum_signals
from .pv5 import CSI500PV5Strategy, PV5RebalancePlanner
from .registry import (
    StrategyDescriptor,
    StrategyRegistry,
    build_builtin_registry,
)

__all__ = [
    "CrossSectionalMomentumStrategy",
    "CSI500PV5Strategy",
    "PV5RebalancePlanner",
    "PointInTimeResearchView",
    "SelectionStrategy",
    "StrategyContext",
    "StrategyDescriptor",
    "StrategyQualityIssue",
    "StrategyRegistry",
    "StrategyRequirements",
    "StrategyResult",
    "StrategySelection",
    "build_builtin_registry",
    "build_momentum_signals",
    "resolve_strategy_selection",
    "validate_strategy_result",
]
