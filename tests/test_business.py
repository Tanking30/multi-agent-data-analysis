"""Hand-counted contracts for business analysis and forecast boundaries."""

from datetime import date, timedelta
from decimal import Decimal
import math

import pytest

from studio.catalog import defaults, demo, save
from studio.combine import Combination, combine
from studio.exports import export
from studio.planning import Plan
from studio.provider import Config, Provider
from studio.semantic import AD_METRICS, METRICS
from studio.storage import UserError, Workspace, encode
from studio.tasks import Job
from studio.tickets import list_tickets
from tests.test_combine import csv
from tests.test_flows import ask, imported
from tests.test_provider import stub


EVENTS = """事件时间,用户编号,注册日期,事件,渠道,订单号,金额
2026-01-01 09:00,person01,2026-01-01,支付,搜索,d1,100
2026-01-01 09:00,person02,2026-01-01,注册,直播,,
2026-01-02 09:00,person01,2026-01-01,访问,搜索,,
2026-01-02 10:00,person01,2026-01-01,访问,搜索,,
2026-01-03 09:00,person03,2026-01-03,注册,搜索,,
2026-01-04 09:00,person01,2026-01-01,支付,搜索,d2,50
2026-01-04 09:00,person01,2026-01-01,支付,搜索,d2,50
2026-01-04 09:00,person02,2026-01-01,支付,直播,d3,200
2026-01-04 09:00,person03,2026-01-03,访问,搜索,,
2026-01-08 09:00,person01,2026-01-01,访问,搜索,,
2026-01-08 09:00,person04,2026-01-08,注册,直播,,
"""
ADS = """渠道,曝光次数,点击次数,转化次数,广告花费,广告收入
搜索,10,1,1,10,100
直播,990,9,1,20,20
空组,0,0,0,0,0
"""


def data(ws, text=EVENTS, days=8):
    d = defaults(imported(ws, text))
    if days:
        d.start = date(2026, 1, 1)
        d.end = d.start + timedelta(days=days - 1)
        d.confirmed = True
    return save(ws, d)


def run(ws, ds, question, status="done", **kwargs):
    row = ask(ws, ds, question, Provider(Config()), **kwargs)
    assert row["status"] == status, (question, row["progress"])
    if status == "done":
        r = row["result"]
        assert r["evidence"][0]["id"] == "E1"
        assert r["ticket"]["status"] == "na"
        assert all(c["refs"] for c in r["claims"])
        assert all(len(t["columns"]) == len(v) for t in r["tables"] for v in t["rows"])
        assert "person0" not in encode(r)
    return row


def values(row):
    return [None if k["value"] is None else Decimal(k["value"]) for k in row["result"]["kpis"]]


def test_distinct_active_calendar_growth(ws):
    ds = data(ws)
    dau = run(ws, ds, "日活趋势")
    assert dau["result"]["charts"][0]["series"][0]["values"] == list("21130002")
    assert values(run(ws, ds, "周活"))[0] == 2
    assert values(run(ws, ds, "月活"))[0] == 4
    assert values(run(ws, ds, "DAU/MAU"))[0] == Decimal("28.125")
    assert values(run(ws, ds, "按周看新增用户"))[0] == 4
    assert values(run(ws, ds, "2026-01-05 至 2026-01-06 用户增长")) == [0, 0, 3, 0]
    assert values(run(ws, ds, "2026-01-07 至 2026-01-08 用户增长")) == [2, 1, 0, 1]
    run(ws, ds, "用户增长", "clarify")


def test_january_active_mean_followup_and_export(ws):
    ds = data(
        ws,
        """日期,user_id,order_id
2023-01-01,A,01
2023-01-01,A,02
2023-01-01,B,03
2023-01-02,A,04
2023-01-31,A,05
2023-02-01,B,06
2024-01-01,C,07
""",
        None,
    )
    year = run(ws, ds, "2023年日活")
    january = run(ws, ds, "我只要一月份的日活", parent=year["id"])
    assert january["result"]["plan"]["end"] == "2023-01-31"
    assert len(january["result"]["tables"][0]["rows"]) == 3
    assert values(january)[0] == 1
    mean = run(ws, ds, "一月份平均日活", parent=january["id"])
    r = mean["result"]
    assert r["plan"]["active_mean"] is True
    assert r["kpis"][0]["label"] == "日均活跃用户数"
    assert values(mean)[0] == Decimal("1.33")
    assert r["tables"][1]["rows"][0][1:4] == [4, 3, "1.3333"]
    assert "4 人天 ÷ 3 天" in r["claims"][0]["text"]
    assert "期间去重" in encode(r["claims"]) and "订单记录" in encode(r["claims"])
    assert "统计天数" in export(ws, mean["id"], "csv").decode("utf8")
    assert "1.33" in export(ws, mean["id"], "html")
    assert values(run(ws, ds, "二月份呢", parent=mean["id"]))[0] == 1
    assert values(run(ws, ds, "那平均呢", parent=january["id"]))[0] == Decimal("1.33")
    count = run(ws, ds, "多少条记录", parent=mean["id"])
    assert values(count) == [5] and not count["result"]["plan"]["active_mean"]
    pending = run(ws, ds, "一月份平均日活", "clarify")
    assert values(run(ws, ds, "2023年", parent=pending["id"]))[0] == Decimal("1.33")
    assert values(run(ws, ds, "2023", parent=pending["id"]))[0] == Decimal("1.33")
    model, sent = stub()
    live = ask(ws, ds, "2023年一月日均活跃用户数", model, mode="live", consent=True)
    assert live["status"] == "done" and values(live) == values(mean)
    assert sent[0]["draft"]["active_mean"] and sent[0]["draft"]["end"] == "2023-01-31"


def test_confirmed_active_means_and_calendar_denominators(ws):
    ds = data(ws)
    daily = run(ws, ds, "平均 DAU")
    assert values(daily)[0] == Decimal("1.13")
    assert "9 人天 ÷ 8 天" in daily["result"]["claims"][0]["text"]
    assert values(run(ws, ds, "周均活跃用户数"))[0] == Decimal("2.50")
    assert values(run(ws, ds, "月活平均值"))[0] == 4
    assert values(run(ws, ds, "2026年一月三日的留存率")) == [100, 0, None, None]
    by_group = run(ws, ds, "按渠道看平均日活")["result"]["tables"][1]["rows"]
    assert {r[0]: r[1:3] for r in by_group} == {"整体": [9, 8], "搜索": [6, 8], "直播": [3, 8]}
    run(ws, ds, "记录数", "clarify", plan=Plan(metric="rows", active_mean=True))


def test_group_activity_uses_each_observed_calendar(ws):
    ds = data(ws, EVENTS, None)
    row = run(ws, ds, "按渠道看平均日活")
    summary = row["result"]["tables"][1]
    assert summary["columns"][-1] == "期间去重人数"
    assert {r[0]: r[1:] for r in summary["rows"]} == {
        "整体": [9, 5, "1.8000", 4],
        "搜索": [6, 5, "1.2000", 2],
        "直播": [3, 3, "1.0000", 2],
    }
    assert "期间去重人数" in export(ws, row["id"], "csv").decode("utf-8")
    assert "逐日去重" in ask(ws, ds, "平均日活怎么算？", Provider(Config()))["result"]["docs"][0]["text"]


def test_active_records_with_missing_user_ids(ws):
    ds = data(
        ws, EVENTS + "2026-01-02 12:00,,2026-01-01,访问,搜索,,\n2026-01-03 09:00,  ,2026-01-01,访问,直播,,\n"
    )
    for question in ("平均日活", "按渠道看周活", "月活"):
        row = run(ws, ds, question, "blocked")
        assert "2 条" in row["progress"] and "用户编号" in row["progress"]
    assert values(run(ws, ds, "2026年一月一日的日活"))[0] == 2
    assert "1 条" in run(ws, ds, "渠道=搜索，日活", "blocked")["progress"]
    run(ws, ds, "次日留存率", "blocked")


def test_activity_long_history_limit_and_gap_fill(ws):
    start = date(2014, 1, 1)
    lines = "日期,用户ID,渠道\n" + "".join(f"{start + timedelta(days=i)},A,搜索\n" for i in range(3660))
    ds = data(ws, lines, None)
    full = run(ws, ds, "日活 DAU怎么样？")
    assert len(full["result"]["tables"][0]["rows"]) == 3660
    assert values(full)[0] == 1
    grouped = run(ws, ds, "按渠道看平均日活")
    assert len(grouped["result"]["charts"][0]["labels"]) == 3660
    longer = data(ws, lines + f"{start + timedelta(days=3660)},A,搜索\n", None)
    assert "3,660" in run(ws, longer, "日活", "blocked")["progress"]
    ninth = data(ws, "日期,用户ID,渠道\n" + "".join(f"2023-01-01,U{i},G{i}\n" for i in range(9)), None)
    assert "8 个分组" in run(ws, ninth, "按渠道看日活", "blocked")["progress"]
    draft = defaults(imported(ws, "日期,用户ID\n2014-01-01,A\n2024-01-08,B\n"))
    draft.start, draft.end, draft.confirmed = start, start + timedelta(days=3659), True
    filled = run(ws, save(ws, draft), "日活")
    assert len(filled["result"]["tables"][0]["rows"]) == 3660
    assert filled["result"]["tables"][0]["rows"][1][1] == 0


def test_active_by_channel_distinct_with_cross_channel_user(ws):
    ds = data(ws, EVENTS + "2026-01-08 10:00,person01,2026-01-01,访问,直播,,\n")
    for code, last, grouped in [("日活", 2, [1, 2]), ("周活", 2, [1, 2]), ("月活", 4, [2, 3])]:
        row = run(ws, ds, "按渠道看" + code + "趋势")
        assert values(row)[0] == last
        series = row["result"]["charts"][0]["series"]
        assert sorted(int(s["values"][-1]) for s in series) == grouped
        assert row["result"]["tables"][0]["rows"][-1][1] == last
    assert values(run(ws, ds, "渠道=直播，最近1天日活"))[0] == 2


def test_retention_denominators_followup_and_export(ws):
    ds = data(ws)
    row = run(ws, ds, "留存率")
    r = row["result"]
    assert [v[:3] for v in r["tables"][0]["rows"]] == [
        ["D1", 3, 2],
        ["D3", 3, 2],
        ["D7", 2, 1],
        ["D30", 0, 0],
    ]
    assert values(row) == [Decimal("66.6667"), Decimal("66.6667"), 50, None]
    assert r["charts"][0]["type"] == "heatmap"
    assert r["charts"][0]["series"][2]["values"] == ["50.0000", None, None]
    one = run(ws, ds, "2026-01-01 的第7天留存率")
    assert values(one) == [50]
    channel = run(ws, ds, "按渠道看", parent=one["id"])
    assert channel["result"]["plan"]["horizon"] == 7
    assert channel["result"]["charts"][0]["series"][0]["values"] == ["100.0000", "0.0000"]
    assert "未满" in export(ws, row["id"], "html")
    assert "person01" not in export(ws, row["id"], "csv").decode("utf8")
    assert "未满" in encode(run(ws, ds, "2026-01-08 的次日留存率")["result"]["claims"])
    run(ws, ds, "第5天留存率", "clarify")
    run(ws, ds, "留存率", "blocked", plan=Plan(metric="business", field="retention", group="用户编号"))
    run(ws, data(ws, days=None), "次日留存率", "blocked")


def test_active_event_revisions_and_invalid_mappings(ws):
    old = data(ws)
    d = defaults(ws.profile(old["table"]))
    d.revision_of = old["id"]
    d.confirmed = True
    d.start, d.end = date(2026, 1, 1), date(2026, 1, 8)
    d.business.active_events = ["访问"]
    revised = save(ws, d)
    assert revised["version"] == 2
    assert values(run(ws, old, "第3天留存率"))[0] == Decimal("66.6667")
    assert values(run(ws, revised, "第3天留存率"))[0] == 0
    d.business.columns["event"] = "注册日期"
    with pytest.raises(UserError, match="同一列"):
        save(ws, d)
    d.business.columns["event"] = "事件"
    d.fields["事件"].role = "private"
    with pytest.raises(UserError, match="受限"):
        save(ws, d)


def test_ordered_funnel_not_independent_sets(ws):
    d = defaults(
        imported(
            ws,
            """时间,用户ID,事件
2026-01-01 10:10,1,A
2026-01-01 10:12,1,C
2026-01-01 10:13,1,B
2026-01-01 10:15,1,C
2026-01-01 10:00,2,A
2026-01-01 10:00,2,B
2026-01-01 10:01,2,C
2026-01-01 10:00,3,A
2026-01-01 10:02,3,B
2026-01-02 10:05,3,C
2026-01-01 10:10,4,C
""",
        )
    )
    d.business.funnel_steps = ["A", "B", "C"]
    ds = save(ws, d)
    row = run(ws, ds, "2026-01-01 的转化漏斗")
    assert values(row) == [Decimal("33.3333"), 3, 1]
    assert row["result"]["charts"][0]["series"][0]["values"] == ["3", "2", "1"]
    assert values(run(ws, ds, "转化漏斗")) == [Decimal("66.6667"), 3, 2]


def test_ads_weighted_rates_filter_and_empty_denominator(ws):
    ds = data(ws, ADS, None)
    overview = run(ws, ds, "按渠道看广告投放效果")
    assert values(overview) == [1, 20, 3, 30, 15, 4]
    assert overview["result"]["charts"][0]["series"][0]["values"][-1] is None
    for code, v in zip(["CTR", "CVR", "CPC", "CPM", "CPA", "ROAS"], [1, 20, 3, 30, 15, 4], strict=True):
        assert values(run(ws, ds, code)) == [v]
    row = run(ws, ds, "按渠道看广告点击率前1名")
    assert row["result"]["charts"][0]["labels"] == ["搜索"]
    assert values(row) == [1]
    assert values(run(ws, ds, "渠道=搜索，广告点击率")) == [10]
    assert values(run(ws, ds, "渠道=空组，CTR")) == [None]
    run(ws, ds, "按月看CTR", "clarify")
    run(ws, ds, "转化率", "clarify")
    for v in ["-1", "1.3", "未填", ""]:
        run(ws, data(ws, ADS.replace("990", v), None), "CTR", "blocked")


def test_value_metrics_exclude_repeated_order_and_immature_users(ws):
    ds = data(ws)
    assert values(run(ws, ds, "ARPU")) == [Decimal("87.50"), 4]
    assert values(run(ws, ds, "复购率")) == [50, 2]
    assert values(run(ws, ds, "购买周期")) == [3, 3]
    assert values(run(ws, ds, "3日LTV")) == [Decimal("33.33"), 3]
    assert values(run(ws, ds, "2026-01-01 注册的4天LTV")) == [175, 2]
    assert values(run(ws, ds, "RFM"))[0] == 2
    conflict = EVENTS + "2026-01-04 09:00,person01,2026-01-01,支付,搜索,d2,60\n"
    run(ws, data(ws, conflict), "ARPU", "blocked")
    unstable = EVENTS + "2026-01-05 09:00,person01,2026-01-02,访问,搜索,,\n"
    run(ws, data(ws, unstable), "留存率", "blocked")


def test_ab_binary_user_dedup_and_small_samples(ws):
    raw = "用户编号,实验分组,是否转化\n" + "".join(
        f"{arm}{i},{arm},{int(i < success)}\n" for arm, success in [("A", 20), ("B", 40)] for i in range(100)
    )
    row = run(ws, data(ws, raw + "A0,A,0\n", None), "A/B实验转化率显著吗")
    assert values(row) == [20, 40, 20]
    analysis = row["result"]["tables"][1]["rows"][0]
    assert float(analysis[1]) == pytest.approx(7.6041, abs=0.001)
    assert float(analysis[2]) == pytest.approx(32.3959, abs=0.001)
    assert analysis[-1] == pytest.approx(math.erfc(0.2 / math.sqrt(2 * 0.3 * 0.7 * 0.02)))
    for error in ["A0,B,1", "Bob,A,3", "C1,C,0"]:
        run(ws, data(ws, raw + error + "\n", None), "A/B测试", "blocked")
    small = run(ws, data(ws, "用户编号,实验分组,是否转化\na,A,0\nb,B,1\n", None), "A/B实验")
    assert len(small["result"]["tables"]) == 1 and "描述统计" in encode(small["result"]["claims"])


def test_joined_orders_multistep_and_reconciliation(job):
    main = csv(
        job,
        "orders",
        "日期,订单号,商品编号,销售额\n2026-01-01,o1,a,10\n2026-01-02,o2,b,50\n2026-01-03,o3,a,30\n2026-01-04,o4,b,5",
    )
    lookup = csv(job, "products", "货号,商品,渠道\na,笔,甲\nb,纸,乙")
    p = combine(
        job,
        Combination(
            mode="join", tables=[main, lookup], joins=[dict(kind="left", keys=[("商品编号", "货号")])]
        ),
    )
    d = defaults(p)
    d.start, d.end, d.confirmed = date(2026, 1, 1), date(2026, 1, 4), True
    ws = job.ws
    ds = save(ws, d)
    row = run(ws, ds, "2026-01-03 至 2026-01-04 为什么销售额下降了？")
    assert values(row) == [35]
    assert row["result"]["kpis"][0]["before"] == "60.00"
    assert len(row["result"]["charts"]) == 2
    for t in row["result"]["tables"]:
        assert sum(Decimal(v[3]) for v in t["rows"]) == -25
    filtered = run(ws, ds, "渠道=甲，销售额为什么下降？", parent=row["id"])
    assert values(filtered) == [30]
    rolling = run(ws, ds, "销售额2日移动平均")
    assert rolling["result"]["charts"][0]["series"][1]["values"] == [None, "30.00", "40.00", "17.50"]
    assert values(run(ws, ds, "累计销售额")) == [95, 5]
    assert not list_tickets(ws)


def test_forecast_chronological_holdout(ws):
    sales = "日期,销售额\n" + "".join(
        f"{date(2026, 1, 1) + timedelta(days=i)},{i % 7 + 1 + (100 if i >= 49 else 0)}\n" for i in range(56)
    )
    ds = data(ws, sales, 56)
    row = run(ws, ds, "未来14天销售额预测")
    assert values(row) == [1456, 100, Decimal("96.1538")]
    r = row["result"]
    assert [Decimal(v[2]) for v in r["tables"][1]["rows"]] == list(range(1, 8))
    assert r["tables"][0]["rows"][0][0] == "2026-02-26"
    assert r["charts"][0]["series"][0]["values"][-14:] == [None] * 14
    assert r["charts"][0]["series"][1]["values"][:28] == [None] * 28
    run(ws, ds, "最近41天销售额预测", "blocked")
    run(ws, ds, "预测未来91天销售额", "clarify")
    run(ws, ds, "预测未来0天销售额", "clarify")


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    ws = Workspace(tmp_path_factory.mktemp("metric-samples"))
    return ws, {k: demo(Job(ws, ws.start("scan"), "scan"), k)["dataset"] for k in ["growth", "ads"]}


@pytest.mark.parametrize("code", list(METRICS))
def test_all_metrics_through_agents(samples, code):
    ws, sets = samples
    ds = sets["ads" if code in AD_METRICS else "growth"]
    row = run(ws, ds, METRICS[code]["name"] + "怎么样？")
    assert row["result"]["plan"]["field"] == code
    assert [s["task"] for s in row["trace"]] == [
        "definitions",
        "plan",
        "query",
        "calc",
        "interpret",
        "review",
    ]
    assert row["result"]["usage"]["calls"] == 0
    assert any(v["title"] == METRICS[code]["name"] for v in row["result"]["docs"])
    assert "U1234" not in export(ws, row["id"], "html")


def test_churn_validation_windows_and_mock_model(samples):
    ws, sets = samples
    ds = sets["growth"]
    run(ws, ds, "最近62天用户流失预测", "blocked")
    run(ws, ds, "预测未来30天流失风险", "clarify")
    model, sent = stub()
    row = ask(ws, ds, "用户流失预测", model, mode="live", consent=True)
    assert row["status"] == "done" and len(sent) == 3
    assert all("U1234" not in encode(payload) and "source.facts" not in encode(payload) for payload in sent)
    assert sent[0]["draft"]["horizon"] == 7
    r = row["result"]
    assert 0 <= float(r["kpis"][0]["value"]) <= 100
    assert 0 <= float(r["kpis"][3]["value"]) <= 1
    meta = r["evidence"][1]["data"]
    assert meta["验证标签起止"] == ["2026-12-14", "2026-12-20"]
    assert meta["预测标签起止"] == ["2026-12-21", "2026-12-27"]
    assert sum(v[2] for v in r["tables"][0]["rows"]) == 1177
    assert not list_tickets(ws)


def test_protect_cohort_population_and_dates(ws):
    ds = data(ws)
    run(ws, ds, "事件=访问，次日留存率", "clarify")
    run(ws, ds, "按事件看留存率", "clarify")
    run(ws, ds, "订单号=d1，观察期LTV", "blocked")
    run(ws, ds, "事件=支付，3日LTV", "clarify")
    raw = "时间,用户编号,注册日期,事件\n2026-01-01,A,2026-01-01,注册\n2026-01-02,A,2026-01-01,访问\n,B,2026-01-01,注册\n"
    run(ws, data(ws, raw, 2), "次日留存率", "blocked")
    unstable = EVENTS + "2026-01-02 08:22,person01,2026-01-01,访问,直播,,\n"
    run(ws, data(ws, unstable), "渠道=搜索，留存率", "blocked")
    day = run(ws, ds, "2026年1月3日的留存率")
    assert values(day) == [100, 0, None, None]
    both = run(ws, ds, "次日和7日留存率")
    assert len(values(both)) == 4
    assert values(run(ws, ds, "1/3/7/30天留存率")) == values(both)
    signup_only = data(ws, "注册日期,用户ID\n2026-01-01,A\n2026-01-02,B\n")
    run(ws, signup_only, "次日留存率", "clarify")
    assert values(run(ws, signup_only, "新增用户"))[0] == 2
    assert values(run(ws, ds, "7日留存率")) == [50]
    assert values(run(ws, ds, "留存率D7")) == [50]
    dau = run(ws, ds, "日活")
    count = run(ws, ds, "2026-01-02 有多少条记录", parent=dau["id"])
    assert values(count) == [2] and count["result"]["plan"]["metric"] == "rows"


def test_no_silent_target_substitution(ws, samples):
    ds = data(ws, ADS, None)
    run(ws, ds, "搜索渠道的点击率", "clarify")
    run(ws, ds, "渠道名=搜索，点击率", "clarify")
    run(ws, ds, "只看搜索渠道，点击率", "clarify")
    assert values(run(ws, ds, "渠道=搜索，点击率")) == [10]
    assert values(run(ws, ds, "按渠道看点击率")) == [1]
    db, sets = samples
    run(db, sets["growth"], "下单转化率", "clarify")
    run(db, sets["growth"], "从点击到支付的转化率", "clarify")
    run(db, sets["ads"], "预测未来7天销量", "clarify")
    run(db, sets["ads"], "销售额为什么下降？")
    run(db, sets["growth"], "只看华东渠道日活", "clarify")
    run(db, sets["growth"], "华东次日留存率", "clarify")
