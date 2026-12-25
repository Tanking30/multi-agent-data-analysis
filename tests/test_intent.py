from datetime import date

import pytest

from studio.catalog import defaults, MAPPING
from studio.planning import Clarify, Unsupported, parse, validate


def source(kind):
    fields = [{"name": name, "role": "dimension"} for name in MAPPING[kind].values()]
    cfg = defaults({"fields": fields, "file": "test", "id": "test", "name": "测试"})
    return {
        **cfg.model_dump(mode="json"),
        "sample": "mix" if kind == "payment" else "",
        "confirmed": True,
        "start": "2010-12-01",
        "end": "2026-12-20",
    }


def test_followup_resolves_month_in_context():
    ds = source("retail")
    first = parse(ds, "2011 年 11 月比 10 月，正向开票额和发票数各变动多少？")
    assert first.compare
    assert first.periods()[0] == (date(2011, 10, 1), date(2011, 10, 31))
    top = parse(ds, "按客户所在国家看 11 月前三名", first.model_dump())
    assert top.start == first.start and top.group == "Country" and top.limit == 3 and top.metric == "gross"
    next_month = parse(ds, "10 月呢", top.model_dump())
    assert next_month.start == date(2011, 10, 1)
    assert parse(ds, "只看英国呢", top.model_dump()).filters == {"Country": "United Kingdom"}
    with pytest.raises(Clarify):
        parse(ds, "11 月销售额比上月怎样？")


@pytest.mark.parametrize(
    "q",
    [
        "2011 年 11 月比 9 月正向开票额如何？",
        "2011 年 11 月同比正向开票额如何？",
        "2011 年 11 月只看加拿大的正向开票额",
        "2011 年 11 月英国和法国正向开票额",
    ],
)
def test_do_not_ignore_an_unsupported_comparison_or_scope(q):
    with pytest.raises((Clarify, Unsupported)):
        parse(source("retail"), q)


def test_time_range_and_period_handling():
    ds = source("retail")
    p = parse(ds, "2011 年 10 月到 11 月每月正向开票额")
    assert (p.start, p.end, p.grain) == (date(2011, 10, 1), date(2011, 11, 30), "month")
    with pytest.raises(Clarify):
        validate(ds, parse(ds, "本月正向开票额环比"))
    with pytest.raises(Clarify):
        parse(ds, "2011-02-29 正向开票额")


def test_chinese_calendar_tokens_and_month_context():
    ds = source("generic")
    for q in ("2023年一月", "二〇二三年一月份", "2023年1月份", "2023-01"):
        plan = parse(ds, q + "日活有多少")
        assert (plan.start, plan.end) == (date(2023, 1, 1), date(2023, 1, 31))
    for q in ("2023年十一月至十二月份", "2023年11月到12月"):
        plan = parse(ds, q + "的日活")
        assert (plan.start, plan.end) == (date(2023, 11, 1), date(2023, 12, 31))
    plan = parse(ds, "2024年二月二十日至二十九日的日活")
    assert (plan.start, plan.end) == (date(2024, 2, 20), date(2024, 2, 29))
    plan = parse(ds, "2023年1月1日至1月31日的日活")
    assert (plan.start, plan.end) == (date(2023, 1, 1), date(2023, 1, 31))
    for q in ("一月份日活", "2023年十三月日活", "2023年二月二十九日的日活"):
        with pytest.raises(Clarify):
            parse(ds, q)
    comparison = parse(source("retail"), "2011年十一月比十月正向开票额怎么样")
    assert comparison.compare and comparison.start == date(2011, 11, 1)


def test_month_followup_ranges_and_retention_windows():
    ds = source("generic")
    prior = parse(ds, "2023年日活").model_dump()
    for q in ("一月一日到一月三日", "一月一日至三日", "1月1号至3号"):
        plan = parse(ds, q + "的日活", prior)
        assert (plan.start, plan.end) == (date(2023, 1, 1), date(2023, 1, 3))
    for q in ("2023年一月7天留存率", "2023年一月份的第七天留存率"):
        plan = parse(ds, q)
        assert (plan.start, plan.end, plan.horizon) == (date(2023, 1, 1), date(2023, 1, 31), 7)
    for q in ("最近一个月日活", "过去三个月日活", "一月上旬日活", "一月下旬平均日活"):
        with pytest.raises(Clarify):
            parse(ds, q, prior)
    multi_year = parse(ds, "2023-01-01 至 2024-12-31 日活")
    with pytest.raises(Clarify):
        parse(ds, "一月份平均日活", multi_year.model_dump())


def test_payment_scope():
    ds = source("payment")
    assert parse(ds, "上周华东支付 GMV 环比").metric == "paid"
    assert parse(ds, "上周华东支付人数环比").metric == "payers"
    assert parse(ds, "上周华东支付转化率环比").metric == "conversion"
    assert parse(ds, "上周华东人均支付金额").metric == "arpu"
    with pytest.raises(Clarify):
        parse(ds, "上周北京支付 GMV 环比怎么样")
    with pytest.raises(Clarify):
        parse(ds, "上周华东和华南支付 GMV 环比")
    with pytest.raises(Clarify):
        parse(ds, "上周销售额环比")


@pytest.mark.parametrize(
    "question",
    [
        "上周华东 iOS 支付 GMV 环比",
        "上周不含华东的支付 GMV 环比如何？",
        "请按渠道统计上周华东支付 GMV 环比",
        "上周华东自然渠道支付 GMV 为什么下降？",
        "上周华东新客支付 GMV 环比",
        "上周华东支付 GMV 环比，只看上海",
        "上周华东支付 GMV 环比，排除退款",
    ],
)
def test_unconfirmed_payment_filters_require_clarification(question):
    with pytest.raises(Clarify):
        parse(source("payment"), question)


def test_payment_comparison_dates_and_regions():
    ds = source("payment")
    assert parse(ds, "上上周华东支付 GMV").start == date(2026, 12, 7)
    for q in ["上周华东支付 GMV 相比前一周有什么变化？", "上周和上上周华东支付 GMV 对比"]:
        p = validate(ds, parse(ds, q))
        assert p.compare and p.start == date(2026, 12, 14)
        assert p.filters == {"地区": "华东"}
    assert parse(ds, "上周地区=北京，支付 GMV 环比").filters == {"地区": "北京"}


def test_taxi_full_month_bounds():
    ds = source("taxi")
    p = parse(ds, "按上车时间，2024年1月按上车区统计记录数前3")
    assert (p.start, p.end, p.group, p.limit) == (date(2024, 1, 1), date(2024, 1, 31), "PULocationID", 3)
    with pytest.raises(Unsupported):
        parse(ds, "按下车时间，2024年1月多少条行程记录？")


def test_ambiguous_fields():
    ds = source("generic")
    ds["fields"] = {n: {"role": "number", "alias": ""} for n in ("成本", "收入")}
    assert parse(ds, "2026 年 1 月收入合计").metric == "sum"
    with pytest.raises(Clarify):
        parse(ds, "成本和收入求和")
    with pytest.raises(Clarify):
        parse(ds, "收入和成本的差额是多少？")
