from concurrent.futures import ThreadPoolExecutor
from studio.planning import Plan
from studio.storage import Workspace
from studio.tickets import apply_rule, list_tickets, receipt


def trigger(ws, after=80000000, *, region="华东", version=1, fault="", mode="offline", dataset="stable"):
    ds = dict(
        family=dataset,
        version=version,
        kind="payment",
        id=str(version),
        confirmed=True,
        mapping={"region": "地区"},
        currency="CNY",
        zone="Asia/Shanghai",
        success_value="成功",
        name="测试",
        sample="mix",
    )
    p = Plan(metric="paid", compare=True, start="2026-12-14", end="2026-12-20", filters={"地区": region})
    return apply_rule(
        ws, ws.start("analysis"), ds, p, mode, [{"cents": 100000000}, {"cents": after}], False, fault
    )


def test_T16_threshold(ws):
    assert trigger(ws, 90000000)["status"] == "none"
    assert list_tickets(ws) == []
    assert trigger(ws, 89999999)["status"] == "created"
    assert trigger(ws, 0)["status"] == "reused"


def test_T17_duplicate_and_recovery(ws):
    with ThreadPoolExecutor(max_workers=10) as pool:
        answers = list(pool.map(lambda _: trigger(ws), range(10)))
    assert len(set(a["number"] for a in answers)) == 1
    assert sum(a["status"] == "created" for a in answers) == 1
    assert trigger(Workspace(ws.home), fault="receipt_lost")["number"] == answers[0]["number"]
    assert len(list_tickets(ws)) == 1
    assert len(list_tickets(ws)[0]["events"]) == 11
    assert trigger(ws, mode="live")["status"] == "created"
    assert len(list_tickets(ws)) == 2


def test_T17_lost_or_uncertain(ws):
    lost = trigger(ws, fault="receipt_lost")
    assert lost["status"] == "recovered"
    uncertain = trigger(ws, fault="unconfirmed", region="华南")
    assert uncertain["status"] == "pending" and "number" not in uncertain
    assert receipt(ws, uncertain["key"])["status"] == "recovered"
    assert trigger(ws, fault="before_write", region="西南")["status"] == "created"
    assert len(list_tickets(ws)) == 3


def test_T18_revision(ws):
    trigger(ws)
    corrected = trigger(ws, 98000000, version=2)
    assert corrected["status"] == "revised"
    trigger(ws, version=1)
    assert list_tickets(ws)[0]["state"] == "revised"
    assert trigger(ws, region="华南")["status"] == "created"
    assert len(list_tickets(ws)) == 2
