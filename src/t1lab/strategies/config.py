"""Configuration adapter for explicit and legacy strategy selection."""

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional


DEFAULT_STRATEGY_ID = "cross_sectional_momentum"


@dataclass(frozen=True)
class StrategySelection:
    requested_id: str
    parameters: Mapping[str, Any]


def resolve_strategy_selection(
    config: Mapping[str, Any],
    strategy_override: Optional[str] = None,
) -> StrategySelection:
    section = config.get("strategy")
    if section is None:
        parameters: Dict[str, Any] = {}
        if "lookback_sessions" in config:
            parameters["lookback_sessions"] = config["lookback_sessions"]
        if "skip_recent_sessions" in config:
            parameters["skip_recent_sessions"] = config["skip_recent_sessions"]
        requested_id = str(config.get("strategy_id", DEFAULT_STRATEGY_ID))
    else:
        if not isinstance(section, Mapping):
            raise ValueError("strategy configuration must be a mapping")
        requested_id = str(section.get("type", section.get("id", "")))
        if not requested_id:
            raise ValueError("strategy.type is required")
        raw_parameters = section.get("parameters", section.get("params", {}))
        if not isinstance(raw_parameters, Mapping):
            raise ValueError("strategy.parameters must be a mapping")
        parameters = dict(raw_parameters)
    if strategy_override is not None:
        requested_id = strategy_override
    return StrategySelection(requested_id=requested_id, parameters=parameters)
