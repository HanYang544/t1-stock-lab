from datetime import date
import os
from pathlib import Path
import unittest

from t1lab.qlib_adapter import QlibDailyAdapter, QlibDependencyError


class QlibProviderContractTest(unittest.TestCase):
    def test_real_provider_has_historical_csi500_and_readable_prices(self) -> None:
        value = os.environ.get("T1LAB_QLIB_PROVIDER")
        if not value:
            self.skipTest("T1LAB_QLIB_PROVIDER is not configured")
        try:
            adapter = QlibDailyAdapter(
                Path(value), "csi500", "integration-test-v1"
            )
        except QlibDependencyError as error:
            self.skipTest(str(error))
        latest = adapter.members(date(2026, 8, 18))
        older = adapter.members(date(2020, 1, 2))
        self.assertEqual(len(latest), 500)
        self.assertEqual(len(older), 500)
        self.assertNotEqual(set(latest), set(older))
        records = adapter.load_records(latest[:3], date(2026, 8, 14), date(2026, 8, 18))
        self.assertEqual(len(records), 9)
        self.assertTrue(all(record.raw_close is not None for record in records.values()))
