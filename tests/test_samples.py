import csv
import io
import unittest
from collections import Counter
from decimal import Decimal as D

from studio.samples import write_sample


class SampleChecks(unittest.TestCase):
    def test_weekly_traffic_and_payments(self):
        for scenario, expected in [("mix", (4500, 3500)), ("within", (5500, 2500)), ("both", (3900, 3500))]:
            with self.subTest(scenario=scenario):
                sales, traffic = io.StringIO(), io.StringIO()
                write_sample(scenario, sales, traffic)
                sales.seek(0)
                traffic.seek(0)
                next(traffic)
                next(sales)
                visits = {(ts[:10], uid): channel for ts, _, uid, channel in csv.reader(traffic)}
                self.assertEqual(len(visits), 100000)
                seen, channels, amounts = set(), Counter(), Counter()
                for ref, ts, region, currency, status, uid, amount in csv.reader(sales):
                    self.assertNotIn(ref, seen)
                    seen.add(ref)
                    self.assertEqual((region, currency, status), ("华东", "CNY", "成功"))
                    lookup = ts[:10], uid
                    channels[ts[:10], visits.pop(lookup)] += 1
                    amounts[ts[:10]] += D(amount)
                for date, counts in zip(("2026-12-08", "2026-12-15"), ((7500, 2500), expected), strict=False):
                    self.assertEqual((channels[date, "自然"], channels[date, "广告"]), counts)
                    self.assertEqual(amounts[date], 100 * sum(counts))
