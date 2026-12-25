"""Deterministic, entirely synthetic event and advertising examples."""

import csv
import random
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .ingest import stage
from .semantic import Business

FIRST = date(2026, 8, 1)
LAST = date(2026, 12, 20)
CHANNELS = ["搜索", "推荐", "直播", "社交"]
REGIONS = ["华东", "华北", "华南"]


def _events(rng):
    yield [
        "事件时间",
        "用户编号",
        "注册日期",
        "渠道",
        "地区",
        "事件",
        "订单号",
        "金额",
        "实验分组",
        "是否转化",
    ]
    for i in range(20 * ((LAST - FIRST).days + 1)):
        reg = FIRST + timedelta(days=i // 20)
        channel, region = rng.choice(CHANNELS), rng.choice(REGIONS)
        arm = rng.choice(["A", "B"])
        converted = rng.random() < (0.14 if arm == "A" else 0.19)
        tendency = rng.random()
        for offset in [0, 1, 2, 3, 5, 7, 10, 14, 21, 28, 30, 35, 42, 56, 70, 84]:
            day = reg + timedelta(days=offset)
            if day > LAST:
                break
            if offset and rng.random() > (0.12 + tendency * 0.65) / (1 + offset / 22):
                continue
            ts = datetime.combine(day, time(rng.randrange(7, 22), rng.randrange(45)))
            paid = converted if offset == 0 else rng.random() < tendency * 0.38
            steps = 6 if paid else rng.randrange(1, 6)
            for k, event in enumerate(Business().funnel_steps[:steps]):
                order, amount = ("", "")
                if event == "支付":
                    order, amount = f"T{i}-{offset}", rng.randrange(29, 430)
                yield [
                    ts + timedelta(minutes=k),
                    f"U{i}",
                    reg,
                    channel,
                    region,
                    event,
                    order,
                    amount,
                    arm,
                    int(converted),
                ]


def _ads(rng):
    yield [
        "日期",
        "渠道",
        "广告计划",
        "地区",
        "曝光次数",
        "点击次数",
        "广告花费",
        "转化次数",
        "广告收入",
        "销售额",
    ]
    for i in range((LAST - FIRST).days + 1):
        day = FIRST + timedelta(days=i)
        for j, channel in enumerate(CHANNELS):
            views = rng.randint(4000, 6500) + 4 * i + (1800 if day.weekday() >= 5 else 0)
            clicks = round(views * (0.015 + 0.008 * j + rng.random() * 0.01))
            conv = round(clicks * rng.uniform(0.04, 0.12))
            revenue = conv * rng.randint(90, 120)
            yield [
                day,
                channel,
                ["拉新", "回访"][j % 2],
                REGIONS[(i + j) % 3],
                views,
                clicks,
                round(clicks * rng.uniform(1, 3), 2),
                conv,
                revenue,
                revenue + rng.randint(100, 300),
            ]


def business_sample(ws, sample):
    with tempfile.TemporaryDirectory(dir=ws.files) as folder:
        path = Path(folder) / ("合成用户行为与交易.csv" if sample == "growth" else "合成广告投放.csv")
        rows = _events if sample == "growth" else _ads
        with path.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows(rows(random.Random(20261224)))
        return stage(ws, path, temporary=True)
