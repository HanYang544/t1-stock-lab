from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.domain import Signal
from t1lab.pit import FutureDataError
from t1lab.strategies import (
    CrossSectionalMomentumStrategy,
    PointInTimeResearchView,
    StrategyRegistry,
    StrategyResult,
    build_builtin_registry,
    resolve_strategy_selection,
    validate_strategy_result,
)


@dataclass(frozen=True)
class _ResearchRecord:
    sid: str
    feature_date: date
    available_at: datetime
    adjusted_open: Decimal
    adjusted_close: Decimal
    factor: Decimal
    volume_lots: Decimal
    amount: Decimal
    source: str
    version: str


class StrategyRegistryTest(unittest.TestCase):
    def test_builtin_strategy_and_aliases_resolve_to_canonical_id(self) -> None:
        registry = build_builtin_registry()

        self.assertEqual(
            registry.strategy_ids(),
            ("cross_sectional_momentum", "csi500_pv5"),
        )
        self.assertEqual(registry.canonical_id("pv5"), "csi500_pv5")
        self.assertEqual(
            registry.canonical_id("classic_momentum"),
            "cross_sectional_momentum",
        )
        self.assertIsInstance(
            registry.create("momentum"), CrossSectionalMomentumStrategy
        )

    def test_unknown_and_duplicate_strategy_ids_fail_clearly(self) -> None:
        registry = StrategyRegistry()
        registry.register(CrossSectionalMomentumStrategy, aliases=("momentum",))

        with self.assertRaisesRegex(ValueError, "available strategies"):
            registry.create("not_registered")
        with self.assertRaisesRegex(ValueError, "already registered"):
            registry.register(CrossSectionalMomentumStrategy)

    def test_nested_config_is_selected_and_cli_override_has_priority(self) -> None:
        config = {
            "strategy": {
                "type": "cross_sectional_momentum",
                "parameters": {"lookback_sessions": 120, "skip_recent_sessions": 20},
            }
        }

        selected = resolve_strategy_selection(config)
        overridden = resolve_strategy_selection(config, "momentum")

        self.assertEqual(selected.requested_id, "cross_sectional_momentum")
        self.assertEqual(selected.parameters["lookback_sessions"], 120)
        self.assertEqual(overridden.requested_id, "momentum")

    def test_legacy_flat_config_still_defaults_to_momentum(self) -> None:
        selected = resolve_strategy_selection(
            {"lookback_sessions": 5, "skip_recent_sessions": 0}
        )

        self.assertEqual(selected.requested_id, "cross_sectional_momentum")
        self.assertEqual(dict(selected.parameters), {
            "lookback_sessions": 5,
            "skip_recent_sessions": 0,
        })

    def test_runner_boundary_rejects_wrong_signal_date(self) -> None:
        signal_date = date(2026, 8, 12)
        order_date = date(2026, 8, 13)
        bad_signal = Signal(
            signal_date=date(2026, 8, 11),
            decision_time=datetime.combine(
                signal_date,
                time(15, 30),
                tzinfo=ZoneInfo("Asia/Shanghai"),
            ),
            sid="SH600000",
            raw_score=Decimal("1"),
            normalized_score=Decimal("1"),
            rank=1,
            model_name="test",
            model_version="v1",
            feature_set_version="v1",
        )

        with self.assertRaisesRegex(ValueError, "does not match D date"):
            validate_strategy_result(
                StrategyResult({order_date: (bad_signal,)}),
                {order_date: signal_date},
            )

    def test_strategy_data_view_rejects_future_record(self) -> None:
        feature_date = date(2026, 8, 13)
        available_at = datetime.combine(
            feature_date,
            time(15, 30),
            tzinfo=ZoneInfo("Asia/Shanghai"),
        )
        view = PointInTimeResearchView(
            {
                ("SH600000", feature_date): _ResearchRecord(
                    sid="SH600000",
                    feature_date=feature_date,
                    available_at=available_at,
                    adjusted_open=Decimal("10"),
                    adjusted_close=Decimal("10"),
                    factor=Decimal("1"),
                    volume_lots=Decimal("100"),
                    amount=Decimal("100000"),
                    source="test",
                    version="v1",
                )
            }
        )

        with self.assertRaises(FutureDataError):
            view.get(
                "SH600000",
                feature_date,
                datetime.combine(
                    date(2026, 8, 12),
                    time(15, 30),
                    tzinfo=ZoneInfo("Asia/Shanghai"),
                ),
            )
