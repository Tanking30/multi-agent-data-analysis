"""Synthetic acceptance data. No model output or expected answers are stored here."""

import csv

PAYMENT_FIELDS = ["支付流水", "支付时间", "地区", "币种", "支付状态", "用户编号", "实付金额"]
VISIT_FIELDS = ["访问时间", "地区", "用户编号", "渠道"]
# Each channel has (visitors, successful payers). Each visitor belongs to one channel per week.
BASE = ((25000, 7500), (25000, 2500))
SCENARIOS = {
    "mix": ((15000, 4500), (35000, 3500)),
    "within": ((25000, 5500), (25000, 2500)),
    "both": ((15000, 3900), (35000, 3500)),
}


def write_sample(scenario, payments, visits):
    sales, traffic = csv.writer(payments), csv.writer(visits)
    sales.writerow(PAYMENT_FIELDS)
    traffic.writerow(VISIT_FIELDS)
    for week, counts in enumerate((BASE, SCENARIOS[scenario])):
        day = ("2026-12-08", "2026-12-15")[week]
        offset = 0
        for channel, (visitors, payers) in zip(("自然", "广告"), counts, strict=False):
            for i in range(visitors):
                uid = f"U{offset + i:05d}"
                traffic.writerow([day + " 10:00:00", "华东", uid, channel])
                if i < payers:
                    sales.writerow([f"P{week}{uid}", day + " 11:00:00", "华东", "CNY", "成功", uid, "100.00"])
            offset += visitors
