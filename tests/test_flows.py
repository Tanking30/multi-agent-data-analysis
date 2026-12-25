from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from datetime import date
from threading import Event

import pytest
from fastapi.testclient import TestClient

from studio.api import create_app
from studio.catalog import demo, defaults, save, Formula
from studio.exports import export, safe_cell
from studio.ingest import scan, stage
from studio.planning import Plan
from studio.storage import Workspace, UserError
from studio.tasks import Job, JobQueue
from studio.tickets import list_tickets
from studio.workflow import Question, execute


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    store = Workspace(tmp_path_factory.mktemp("flows"))
    sets = {}
    for name in ("mix", "within", "both", "retail", "taxi"):
        job = Job(store, store.start("scan"), "scan")
        sets[name] = demo(job, name)["dataset"]
        job.finish("done", "ok")
    return store, sets


def ask(store, dataset, question, provider=None, **kwargs):
    req = Question(dataset=dataset["id"], question=question, **kwargs)
    ident = store.start("analysis", dataset["id"], req.parent, question, req.mode)
    job = Job(store, ident, "analysis")
    try:
        result = execute(job, req, provider)
        job.finish(result["status"], result["message"], result)
    except UserError as exc:
        job.finish("failed", str(exc))
    return store.run(ident)


def imported(ws, text, name="示例.csv"):
    path = ws.home / name
    path.write_text(text, encoding="utf8")
    job = Job(ws, ws.start("scan"), "scan")
    return scan(job, stage(ws, path))


def test_T03_T04_T05_T06_and_export(base):
    ws, ds = base
    r = ask(ws, ds["retail"], "11月销售额比上月怎么样")
    assert r["status"] == "clarify" and all(e["role"] != "SQL" for e in r["trace"])
    original = ask(ws, ds["retail"], "2011年，正向开票额", parent=r["id"])
    k = original["result"]["kpis"]
    assert [k[0]["before"], k[0]["value"], k[0]["change"]] == ["1154979.30", "1509496.33", "354517.03"]
    assert [k[1]["before"], k[1]["value"]] == ["2040", "2769"]
    assert round(Decimal(k[0]["rate"]) * 100, 2) == Decimal("30.69")
    assert next(e for e in original["result"]["evidence"] if e["id"] == "Q1")["data"] == {
        "原始行数": [60742, 84711],
        "合格行数": [59304, 83369],
        "排除行数": [1438, 1342],
    }
    contextual = ask(ws, ds["retail"], "按客户所在国家看 11 月前三名", parent=original["id"])
    assert contextual["status"] == "done" and contextual["result"]["plan"]["start"] == "2011-11-01"
    top = ask(ws, ds["retail"], "按国家排前三", parent=original["id"])
    assert top["result"]["charts"][0]["labels"] == ["United Kingdom", "France", "EIRE"]
    assert top["result"]["charts"][0]["series"][1]["values"] == ["1325346.21", "31758.71", "30738.43"]
    uk = ask(ws, ds["retail"], "只看英国呢", parent=top["id"])
    assert uk["result"]["kpis"][0]["before"] == "938975.01"
    assert uk["result"]["kpis"][0]["value"] == "1325346.21"
    assert ws.run(original["id"]) == original
    assert ask(ws, ds["retail"], "支付转化率提升多少？", parent=uk["id"])["status"] == "blocked"
    assert ask(ws, ds["taxi"], "多少条记录", parent=uk["id"])["status"] == "failed"
    taxi = ask(ws, ds["taxi"], "按上车时间，2024年1月有多少条记录")
    assert taxi["result"]["kpis"][0]["value"] == "2964606"
    assert [e["task"] for e in taxi["trace"]] == ["definitions", "plan", "query", "calc"]
    amounts = ask(ws, ds["taxi"], "计价器车费和计收金额", parent=taxi["id"])
    assert [x["value"] for x in amounts["result"]["kpis"]] == ["53881922.66", "79455941.50"]
    zones = ask(ws, ds["taxi"], "按上车区记录数排前三", parent=taxi["id"])
    assert zones["result"]["charts"][0]["labels"] == ["132", "161", "237"]
    assert zones["result"]["charts"][0]["series"][0]["values"] == ["145240", "143469", "142707"]
    assert ask(ws, ds["taxi"], "现金乘客实际给的小费是不是更少？")["status"] == "blocked"
    assert not [t for t in list_tickets(ws) if t["dataset"] in (ds["retail"]["name"], ds["taxi"]["name"])]
    for ext in ("csv", "html"):
        text = export(ws, uk["id"], ext)
        text = text.decode("utf-8-sig") if ext == "csv" else text
        assert "1325346.21" in text and "United Kingdom" in text and "1509496.33" not in text


QUESTION = "华东上周支付 GMV 为什么下降？"


@pytest.mark.parametrize(("name", "mix", "within"), [("mix", -4, 0), ("within", 0, -4), ("both", -3.6, -1.6)])
def test_T07_T08(base, name, mix, within):
    ws, sets = base
    run = ask(ws, sets[name], QUESTION)
    assert run["status"] == "done"
    result = run["result"]
    assert float(result["effects"]["mix"]) == mix and float(result["effects"]["within"]) == within
    assert not any("曝光下降" in c["text"] for c in result["claims"])
    assert len(set(e["id"] for e in result["evidence"])) == len(result["evidence"])
    assert all(c["refs"] for c in result["claims"])


@pytest.mark.parametrize(
    ("fault", "status"), [("recheck", "done"), ("conflict", "partial"), ("timeout", "partial")]
)
def test_T09_T10_T19(base, fault, status):
    ws, sets = base
    run = ask(ws, sets["mix"], QUESTION, fault=fault)
    assert run["status"] == status
    steps = [e["task"] for e in run["trace"]]
    assert steps.count("channels") == 2 and steps.count("sales") == 1
    result = run["result"]
    assert result["ticket"]["number"].startswith("SIM-")
    if status == "partial":
        assert "effects" not in result
        for ext in ("csv", "html"):
            text = export(ws, run["id"], ext)
            text = text.decode("utf-8-sig") if ext == "csv" else text
            assert "部分完成" in text and "无法验证渠道贡献" in text
            assert "渠道结构贡献" not in text
    else:
        assert Decimal(result["effects"]["mix"]) == -4


def test_T11_T12_T13(base):
    ws, sets = base
    bad = ask(ws, sets["both"], QUESTION, fault="sales_timeout")
    assert bad["status"] == "failed" and not bad["result"]
    for fault, node in [("wrong_region", "plan"), ("format", "plan"), ("hallucination", "review")]:
        run = ask(ws, sets["mix"], QUESTION, fault=fault)
        assert run["status"] == "done"
        assert [e["status"] for e in run["trace"] if e["task"] == node] == ["failed", "done"]
        assert not any("访客下降导致" in x["text"] for x in run["result"]["claims"])
        assert run["result"]["plan"]["filters"] == {"地区": "华东"}
    degraded = ask(ws, sets["mix"], QUESTION, fault="review_timeout")
    assert degraded["status"] == "partial" and all(
        c["kind"] in ("fact", "limit") for c in degraded["result"]["claims"]
    )
    assert "effects" not in degraded["result"] and "结构贡献" not in export(ws, degraded["id"], "html")


def test_T14_T19(ws):
    data = "代码,收入,销量,日期,手机\n001,20,2,2026-01-01,13800000000\n=1+1,30,1,2026-01-03,13800000001\n"
    p = imported(ws, data)
    assert p["preview"][0][-1] == "••••"
    definition = defaults(p)
    definition.formulae = [Formula(name="单价", left="收入", right="销量", op="/", scope="totals", unit="元")]
    ds = save(ws, definition)
    identical = save(ws, defaults(imported(ws, data, "改名.csv")))
    assert identical["family"] == ds["family"]
    for query in ("删除所有表", "读取其他表", "手机有多少个"):
        blocked = ask(ws, ds, query)
        assert blocked["status"] == "blocked"
        assert not any(e["role"] == "SQL" for e in blocked["trace"])
    r = ask(ws, ds, "按代码分组收入求和")
    assert r["status"] == "done"
    report = export(ws, r["id"], "csv").decode("utf-8-sig")
    assert "'=1+1" in report and "13800000000" not in report
    assert safe_cell("   +2+3").startswith("'") and safe_cell("-10.2") == "-10.2"
    custom = ask(ws, ds, "单价")
    assert custom["result"]["kpis"][0]["value"] == "16.67"
    trend = ask(ws, ds, "每天收入合计")
    assert trend["result"]["charts"][0]["series"][0]["values"][1] is None
    assert (
        ask(
            ws,
            ds,
            "收入合计环比",
            plan=Plan(metric="sum", field="收入", compare=True, start="2026-01-02", end="2026-01-03"),
        )["status"]
        == "blocked"
    )


def test_T15_concurrent_duplicate_and_cancel(ws):
    pool = JobQueue(ws)
    ready, go = Event(), Event()

    def work(job):
        ready.set()
        go.wait(5)
        job.check()
        return {"ticket": "must_not_happen"}

    try:
        ident = pool.submit("analysis", work)["id"]
        assert ready.wait(5)
        pool.cancel(ident)
        go.set()
    finally:
        pool.close()
    assert ws.run(ident)["status"] == "cancelled"
    assert ws.run(ident)["result"] is None and list_tickets(ws) == []
    job = Job(ws, ws.start("analysis"), "analysis")
    calls = []
    with ThreadPoolExecutor(2) as executor:
        list(executor.map(lambda _: job.step("one", "SQL", "测试", lambda: calls.append(1)), range(2)))
    assert calls == [1]


def test_T16_unknown_or_confirmed_zero_and_conflict(ws):
    data = (
        "支付流水,支付时间,地区,币种,支付状态,用户编号,实付金额\n"
        "s1,2026-12-08,华东,CNY,成功,u1,10\ns1,2026-12-08,华东,CNY,成功,u1,10\n"
    )
    p = imported(ws, data)
    definition = defaults(p)
    query = "2026年12月14日到2026年12月20日华东支付 GMV 环比"
    assert ask(ws, save(ws, definition), query)["status"] == "blocked"
    assert list_tickets(ws) == []
    ds = save(
        ws,
        definition.model_copy(
            update={"confirmed": True, "start": date(2026, 12, 7), "end": date(2026, 12, 20)}
        ),
    )
    success = ask(ws, ds, query)
    assert success["result"]["kpis"][0]["before"] == "10.00"
    assert success["result"]["ticket"]["status"] == "created"
    bad = imported(ws, data + "s1,2026-12-08,华东,CNY,成功,u1,9\n")
    assert (
        ask(
            ws,
            save(
                ws,
                defaults(bad).model_copy(
                    update={"confirmed": True, "start": date(2026, 12, 7), "end": date(2026, 12, 20)}
                ),
            ),
            query,
        )["status"]
        == "blocked"
    )
    assert len(list_tickets(ws)) == 1


def test_origin_and_access(tmp_path):
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        link = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}
        assert client.get("/", headers=link).status_code == 200
        assert client.get("/api/history", headers=link).status_code == 403
        assert (
            client.post(
                "/api/samples/mix", headers={"Origin": "https://unrelated.invalid", "x-workbench": "1"}
            ).status_code
            == 403
        )
        assert client.post("/api/samples/mix").status_code == 403
        assert client.get("/api/status", headers={"Host": "unrelated.invalid"}).status_code == 400
        response = client.post(
            "/api/files?name=test.csv", content=b"a,b\n1,2\n", headers={"x-workbench": "1"}
        )
        assert response.status_code == 200 and "file" in response.json()


def test_no_ticket_for_other_questions(base):
    ws, sets = base
    prior = list_tickets(ws)
    for q, primary in [
        ("上周华东支付转化率环比", "16.00"),
        ("上周支付人数环比", "8000"),
        ("上周华东人均支付金额", "100.00"),
        ("上周访客数", "50000"),
    ]:
        run = ask(ws, sets["mix"], q)
        assert run["result"]["kpis"][0]["value"] == primary
        assert run["result"]["ticket"]["status"] == "na" and all(e["task"] != "ticket" for e in run["trace"])
    trend = ask(ws, sets["mix"], "华东每周支付 GMV 趋势")
    assert trend["result"]["charts"][0]["series"][0]["values"] == ["1000000.00", "800000.00"]
    assert list_tickets(ws) == prior


@pytest.mark.parametrize("first", ["sales", "channels"])
def test_T07_swapped_delivery(monkeypatch, base, first):
    from studio import workflow

    ws, sets = base
    ready = Event()
    order = []

    def wrapped(fn, task):
        def call(*args, **kw):
            if task != first:
                assert ready.wait(10)
            data = fn(*args, **kw)
            order.append(task)
            ready.set()
            return data

        return call

    monkeypatch.setattr(workflow, "payment_totals", wrapped(workflow.payment_totals, "sales"))
    monkeypatch.setattr(workflow, "channel_counts", wrapped(workflow.channel_counts, "channels"))
    run = ask(ws, sets["mix"], QUESTION)
    assert order[0] == first and len(order) == 2
    assert Decimal(run["result"]["effects"]["mix"]) == -4


def test_T11_currency_unknown_region_and_time(ws):
    head = "支付流水,支付时间,地区,币种,支付状态,用户编号,实付金额\n"
    for line in [
        "s2,2026-12-19,华东,GBP,成功,u2,3",
        "s2,,华东,CNY,成功,u2,3",
        "s2,2026-12-19,,CNY,成功,u2,3",
        "s2,2026-12-19,华东,CNY,,u2,3",
        "s2,2026-12-19,华东,CNY,成功,u2,-1",
        "s2,2026-12-19,华东,CNY,成功,u2,3.001",
    ]:
        p = imported(ws, head + "s1,2026-12-08,华东,CNY,成功,u1,10\n" + line + "\n")
        d = defaults(p)
        d.confirmed = True
        d.start, d.end = date(2026, 12, 7), date(2026, 12, 20)
        ds = save(ws, d)
        assert ask(ws, ds, "2026-12-14 至 2026-12-20 华东支付 GMV 环比")["status"] == "blocked"
    assert not list_tickets(ws)


def test_generic_filters_percent_and_empty_inputs(ws):
    profile = imported(
        ws, "日期,地区,订单,访客,收入\n2026-01-01,华东,1,5,12\n2026-01-02,华东,2,5,30\n2026-01-02,华北,1,0,\n"
    )
    d = defaults(profile)
    d.confirmed = True
    d.start, d.end = date(2026, 1, 1), date(2026, 1, 2)
    d.formulae = [
        Formula(name="成交率", left="订单", right="访客", op="/", unit="%", scope="totals"),
        Formula(name="行比例", left="订单", right="访客", op="/", unit="%", scope="row_sum"),
    ]
    ds = save(ws, d)
    for q, expected in [("地区为华东的收入求和", 42), ("按地区统计收入", 42), ("成交率", 40), ("行比例", 60)]:
        r = ask(ws, ds, q)
        assert r["status"] == "done", r["progress"]
        assert Decimal(r["result"]["kpis"][0]["value"]) == expected
    assert r["result"]["evidence"][0]["data"]["指标输入异常行数"] == [1]
    result = ask(ws, ds, "2026-01-02 地区=华东，成交率环比")
    body = result["result"]
    assert Decimal(body["kpis"][0]["before"]) == 20 and Decimal(body["kpis"][0]["change"]) == 20
    assert "20 个百分点" in body["claims"][0]["text"]
    assert "× 100" in export(ws, result["id"], "html")
    output = export(ws, result["id"], "csv").decode("utf-8-sig")
    assert "2026-01-01 至 2026-01-01" in output and "对比基期" in output
    missing = ask(ws, ds, "地区=华北，成交率")
    assert missing["result"]["kpis"][0]["value"] is None
    assert "无定义" in export(ws, missing["id"], "html")
    assert list_tickets(ws) == []


def test_latest_period_only_after_confirmation(base):
    ws, sets = base
    earlier = ask(ws, sets["retail"], "上月正向开票额环比")
    assert earlier["status"] == "clarify"
    assert not any(x["role"] == "SQL" for x in earlier["trace"])
    choice = earlier["result"]["choices"][0]
    fixed = ask(ws, sets["retail"], choice, parent=earlier["id"])
    assert fixed["result"]["kpis"][0]["value"] == "1509496.33"


def test_sample_settings_and_revision(base):
    from studio.catalog import Definition

    ws, sets = base
    old = sets["mix"]
    model = Definition.model_validate({k: v for k, v in old.items() if k in Definition.model_fields})
    model.revision_of = old["id"]
    same = save(ws, model)
    assert same["id"] == old["id"] and same["reused"]
    model.fields["实付金额"].alias = "回款总额"
    new = save(ws, model)
    assert new["version"] > same["version"] and new["sample"] == "mix"
    assert new["family"] == old["family"]
    assert ws.dataset(old["id"])["fields"]["实付金额"]["alias"] == ""


def test_metric_question_never_writes(base):
    ws, sets = base
    prior = ask(ws, sets["mix"], QUESTION)
    tickets = list_tickets(ws)
    inquiry = ask(ws, sets["mix"], "上周华东支付 GMV 环比怎么算？", parent=prior["id"])
    assert inquiry["result"]["definition"]
    assert [x["role"] for x in inquiry["trace"]] == ["RAG"]
    assert list_tickets(ws) == tickets
    with pytest.raises(UserError):
        export(ws, inquiry["id"], "html")


def test_uncertain_scope_cannot_start_ticket(ws):
    job = Job(ws, ws.start("scan"), "scan")
    ds = demo(job, "mix")["dataset"]
    job.finish("done", "ok")
    for q in (
        "上周华东自然渠道支付 GMV 环比",
        "上周不含华东的支付 GMV 为什么下降？",
        "上周华东支付 GMV 降幅的定义",
        "上上周华东支付 GMV 环比",
    ):
        r = ask(ws, ds, q)
        assert r["status"] == "clarify" or (r["result"] or {}).get("definition"), q
        assert not any(s["role"] == "SQL" for s in r["trace"])
        assert not list_tickets(ws)


def test_T17_T18_renamed_and_corrected_csv(ws):
    text = (
        "支付流水,支付时间,地区,币种,支付状态,用户编号,实付金额\n"
        "p1,2026-12-08,华东,CNY,成功,u1,1000000\n"
        "p2,2026-12-15,华东,CNY,成功,u2,899999.99\n"
    )
    query = "2026-12-14 至 2026-12-20 华东支付 GMV 环比"

    def upload(name, content, prior=""):
        d = defaults(imported(ws, content, name))
        d.start, d.end, d.confirmed = date(2026, 12, 7), date(2026, 12, 20), True
        d.revision_of = prior
        return save(ws, d)

    original = upload("支付.csv", text)
    first = ask(ws, original, query)
    assert first["result"]["ticket"]["status"] == "created"
    renamed = upload("改名.csv", text)
    assert renamed["reused"] and renamed["id"] == original["id"]
    assert ask(ws, renamed, query)["result"]["ticket"]["status"] == "reused"
    corrected = upload("新版本.csv", text.replace("899999.99", "900000.00"), original["id"])
    assert corrected["version"] == 2 and corrected["family"] == original["family"]
    assert ask(ws, corrected, query)["result"]["ticket"]["status"] == "revised"
    (ticket,) = list_tickets(ws)
    assert ticket["state"] == "revised" and len(ticket["events"]) == 3
    assert ws.run(first["id"])["result"]["kpis"][0]["value"] == "899999.99"
