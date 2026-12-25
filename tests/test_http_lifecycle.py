"""Check idempotency across full API submissions, worker cancellation and process recovery."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient

from studio import workflow
from studio.api import create_app
from studio.provider import Config, Provider

HEADERS = {"x-workbench": "1"}
QUESTION = "上周华东支付 GMV 为什么下降？"


def client_for(path):
    return TestClient(create_app(path, Provider(Config())), base_url="http://127.0.0.1", headers=HEADERS)


def submit(client, endpoint, body=None):
    res = client.post("/api/" + endpoint, json=body or {})
    assert res.status_code == 200, res.text
    return res.json()["id"]


def wait_for(client, ident):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        r = client.get("/api/runs/" + ident).json()
        if r["status"] not in {"queued", "running", "reviewing"}:
            return r
        time.sleep(0.08)
    raise AssertionError("本机运行未进入终态")


def test_T17_ten_submissions_and_restart(tmp_path):
    with client_for(tmp_path) as api:
        ds = wait_for(api, submit(api, "samples/mix"))["result"]["dataset"]
        body = dict(dataset=ds["id"], question=QUESTION)
        with ThreadPoolExecutor(max_workers=10) as pool:
            ids = list(pool.map(lambda _: submit(api, "ask", body), range(10)))
        runs = [wait_for(api, i) for i in ids]
        assert {r["status"] for r in runs} == {"done"}
        receipts = [r["result"]["ticket"] for r in runs]
        assert sum(r["status"] == "created" for r in receipts) == 1
        assert {r["number"] for r in receipts} == {"SIM-00001"}
        assert len(api.get("/api/tickets").json()) == 1
    with client_for(tmp_path) as api:
        changed = dict(body, question="请分析华东上周支付 GMV 的环比变化", fault="receipt_lost")
        repeated = wait_for(api, submit(api, "ask", changed))
        assert repeated["result"]["ticket"]["status"] == "recovered"
        tickets = api.get("/api/tickets").json()
        assert len(tickets) == 1 and tickets[0]["number"] == "SIM-00001" and len(tickets[0]["events"]) == 11
        assert len(api.get("/api/history").json()) == 11
        for run in runs[:2]:
            assert api.get(f"/api/runs/{run['id']}/export/html").status_code == 200
            assert api.get(f"/api/runs/{run['id']}").json() == run
        assert len(api.get("/api/tickets").json()[0]["events"]) == 11


def test_T15_cancel_during_actual_payment_then_discard_late_return(tmp_path, monkeypatch):
    waiting, release = Event(), Event()
    original = workflow.payment_totals

    def delayed(*args, **kwargs):
        result = original(*args, **kwargs)
        waiting.set()
        assert release.wait(20)
        return result

    monkeypatch.setattr(workflow, "payment_totals", delayed)
    with client_for(tmp_path) as api:
        ds = wait_for(api, submit(api, "samples/mix"))["result"]["dataset"]
        ident = submit(api, "ask", dict(dataset=ds["id"], question=QUESTION))
        try:
            assert waiting.wait(20)
            res = api.post(f"/api/runs/{ident}/cancel", json={}).json()
            assert res["status"] == "cancelled" and not res["result"]
        finally:
            release.set()
    with client_for(tmp_path) as api:
        assert api.get(f"/api/runs/{ident}").json() == res
        assert not api.get("/api/tickets").json()
