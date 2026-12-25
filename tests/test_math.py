from decimal import Decimal as D
from unittest import TestCase

from studio.metrics import channel_effects, contributions, delta, ticket_eligible


class MetricTests(TestCase):
    def test_only_confirmed_decline_over_ten_percent_triggers(self):
        # Values are in the smallest currency unit. Display rounding must not drive actions.
        for before, after, expected in [
            (100_000_000, 90_000_000, False),
            (100_000_000, 89_999_999, True),
            (0, 0, False),
            (100, 0, True),
            (100, None, False),
            (-1, 0, False),
            (100, -1, False),
            (100, 105, False),
        ]:
            with self.subTest(before=before, after=after):
                self.assertEqual(ticket_eligible(before, after), expected)
        self.assertEqual(delta(0, 50), (50, None))
        self.assertEqual(delta(100, 0), (-100, D("-1")))
        self.assertEqual(delta(100, None), (None, None))

    def test_channel_diagnosis(self):
        base = {"自然": (25000, 7500), "广告": (25000, 2500)}
        for after, mix, within in [
            ({"自然": (15000, 4500), "广告": (35000, 3500)}, "-4", "0"),
            ({"自然": (25000, 5500), "广告": (25000, 2500)}, "0", "-4"),
            ({"自然": (15000, 3900), "广告": (35000, 3500)}, "-3.6", "-1.6"),
        ]:
            with self.subTest(after=after):
                parts = channel_effects(base, after)
                self.assertEqual(sum(r["mix"] for r in parts), D(mix))
                self.assertEqual(sum(r["within"] for r in parts), D(within))
        self.assertIsNone(channel_effects(base, {"自然": (200, 5)}))
        self.assertIsNone(channel_effects(base, {"自然": (200, 5), "广告": (0, 0)}))

    def test_fixed_replacement_order(self):
        self.assertEqual(contributions([50000, D(".2"), 100], [50000, D(".16"), 100]), [0, -200000, 0])
        self.assertEqual(contributions([10, 5], [12, 4]), [10, -12])
        changes = contributions([10, D(".5"), 12], [8, D(".25"), 11])
        self.assertEqual(changes, [-12, -24, -2])
        self.assertEqual(sum(changes), 22 - 60)
