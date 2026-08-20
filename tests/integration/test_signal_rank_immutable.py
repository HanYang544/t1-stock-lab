from decimal import Decimal
import unittest

from t1lab.demo import _securities, _signals, _snapshots
from t1lab.domain import AccountState
from t1lab.portfolio import TopKEqualWeightBuilder


class SignalRankImmutableTest(unittest.TestCase):
    def test_d1_tradability_does_not_rewrite_frozen_ranks(self) -> None:
        signals = _signals("Asia/Shanghai")
        before = [(signal.sid, signal.rank, signal.raw_score) for signal in signals]
        builder = TopKEqualWeightBuilder(
            _securities(), 2, Decimal("0.10"), Decimal("0.45")
        )
        targets = builder.build(
            signals, AccountState(cash=Decimal("100000")),
            _snapshots()[signals[0].signal_date.replace(day=5)],
        )
        after = [(signal.sid, signal.rank, signal.raw_score) for signal in signals]
        self.assertEqual(before, after)
        self.assertEqual([target.sid for target in targets], ["AAA", "DDD", "BBB", "CCC"])
        self.assertIn("replacement_for=AAA", targets[2].reason)
        self.assertIn("replacement_for=DDD", targets[3].reason)
