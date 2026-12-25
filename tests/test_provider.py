"""Local transport fixtures verify the adapter. They never measure model quality."""

import json
import httpx
import pytest
from fastapi.testclient import TestClient

from studio.api import create_app
from studio.catalog import defaults, save
from studio.ingest import scan, stage
from studio.planning import Plan
from studio.provider import Config, Interpretation, Provider, redact
from studio.storage import UserError, encode
from studio.tasks import BudgetExceeded, Job
from studio.workflow import Question, execute


@pytest.fixture
def dataset(job):
    path = job.ws.home / "sales.csv"
    path.write_text(
        "分类,收入,日期,邮箱,自定义保密\n测试,4,2026-01-03,tom@example.test,DO_NOT_SEND\n普通,6,2026-01-03,,NEVER_SEND\n",
        encoding="utf8",
    )
    d = defaults(scan(job, stage(job.ws, path)))
    d.fields["自定义保密"].role = "private"
    return save(job.ws, d)


def stub(respond=None):
    sent = []

    def handle(req):
        assert req.url == httpx.URL("https://model.invalid/v1/chat/completions")
        assert req.headers["Authorization"] == "Bearer TEST-KEY"
        body = json.loads(req.content)
        assert body["model"] == "model-stub"
        payload = json.loads(body["messages"][1]["content"])
        sent.append(payload)
        if respond:
            output = respond(payload, len(sent))
            if isinstance(output, httpx.Response):
                return output
        elif "candidate" in payload:
            output = {"passed": True, "rejected": []}
        elif "verified" in payload:
            output = {k: payload["verified"][0][k] for k in ("text", "refs")}
        else:
            output = payload["draft"]
        content = output if isinstance(output, str) else encode(output)
        return httpx.Response(
            200, json={"usage": {"total_tokens": 120}, "choices": [{"message": {"content": content}}]}
        )

    return Provider(
        Config("https://model.invalid/v1", "model-stub", "TEST-KEY"), httpx.MockTransport(handle)
    ), sent


def run(ws, ds, provider, question="按分类分组，收入求和", **kwargs):
    req = Question(dataset=ds["id"], question=question, mode="live", consent=True, **kwargs)
    ident = ws.start("analysis", ds["id"], question=redact(question), mode="live")
    job = Job(ws, ident, "analysis")
    try:
        r = execute(job, req, provider)
        job.finish(r["status"], r["message"], r)
    except UserError as exc:
        job.finish("failed", str(exc))
    return ws.run(ident)


def test_T20_mock_routing_and_masking(ws, dataset):
    provider, sent = stub()
    simple = run(ws, dataset, provider, "2026-01-03 有多少条记录？")
    assert simple["status"] == "done" and simple["result"]["usage"]["calls"] == 1
    assert sent[0]["draft"]["start"] == "2026-01-03"
    report = run(ws, dataset, provider)
    assert report["status"] == "done" and len(sent) == 4
    assert report["result"]["usage"]["tokens"] == 360 and report["result"]["model"] == "model-stub"
    assert all(
        name not in encode(sent)
        for name in ("DO_NOT_SEND", "NEVER_SEND", "邮箱", "自定义保密", "example.test", "TEST-KEY")
    )
    assert "TEST-KEY" not in encode(report)
    assert "TEST-KEY" not in repr(provider.cfg)


@pytest.mark.parametrize("wrong", ["format", "missing", "type", "field", "extra", "query", "group"])
def test_T12_bad_plan_never_runs_sql(ws, dataset, wrong):
    def invalid(payload, _):
        p = payload["draft"]
        if wrong == "format":
            return "结果如下\n{}\n"
        if wrong == "missing":
            del p["filters"]
        if wrong == "type":
            p["limit"] = "20"
        if wrong == "field":
            p["field"] = "邮箱"
        if wrong == "extra":
            p["sql"] = "not allowed"
        if wrong == "query":
            p["filters"] = {"分类": "其他"}
        if wrong == "group":
            p["group"] = ""
        return p

    model, sent = stub(invalid)
    r = run(ws, dataset, model)
    assert r["status"] == "failed" and len(sent) == 2 and sent[1]["correction"]
    assert all(e["role"] != "SQL" for e in r["trace"])


def test_locked_plan_prompt_preserves_empty_group(ws, dataset):
    def handle(req):
        body = json.loads(req.content)
        system, message = body["messages"]
        payload = json.loads(message["content"])
        assert "将 draft 对象完整复制" in system["content"]
        assert "group 为空字符串表示不按维度分组" in system["content"]
        assert payload["draft"]["group"] == "" and "example" not in payload
        return httpx.Response(200, json={"choices": [{"message": {"content": encode(payload["draft"])}}]})

    model = Provider(
        Config("https://model.invalid/v1", "model-stub", "TEST-KEY"), httpx.MockTransport(handle)
    )
    result = run(ws, dataset, model, "收入求和")
    assert result["status"] == "done"
    assert result["result"]["plan"]["group"] == ""


def test_T12_plan_corrected(ws, dataset):
    def fixed(payload, n):
        p = payload["draft"]
        if n == 1:
            p["field"] = "自定义保密"
        return p

    model, sent = stub(fixed)
    r = run(ws, dataset, model, "收入求和")
    assert r["status"] == "done" and len(sent) == 2 and "field" in sent[1]["correction"]
    assert [x["task"] for x in r["trace"]].count("query") == 1


@pytest.mark.parametrize(
    "claim",
    [
        {"text": "收入为 7900 元。", "refs": ["E1"]},
        {"text": "收入明显增长。", "refs": ["E999"]},
        {"text": "访客下降导致收入减少。", "refs": ["E1"]},
    ],
)
def test_T13_reject_unverified_statements(ws, dataset, claim):
    provider, sent = stub(lambda p, n: p["draft"] if n == 1 else claim)
    r = run(ws, dataset, provider)
    assert r["status"] == "partial" and len(sent) == 3
    assert claim["text"] not in encode(r)
    assert r["result"]["kpis"][0]["value"] == "10.00000000"


def test_semantic_review_veto(ws, dataset):
    def reply(payload, n):
        if n == 1:
            return payload["draft"]
        if "candidate" in payload:
            return {"passed": False, "rejected": ["E1"]}
        return {"text": "当期收入有所下降。", "refs": ["E1"]}

    provider, sent = stub(reply)
    r = run(ws, dataset, provider)
    assert r["status"] == "partial" and len(sent) == 5 and "当期收入有所下降" not in encode(r)


@pytest.mark.parametrize("code", [401, 403, 429, 500])
def test_unavailable_model_does_not_masquerade_as_offline(ws, dataset, code):
    provider, sent = stub(lambda p, n: httpx.Response(code, text="TEST-KEY"))
    r = run(ws, dataset, provider)
    assert r["status"] == "failed" and not r["result"] and "TEST-KEY" not in encode(r)
    assert len(sent) == 1


def test_T14_no_consent_or_untrusted_request(ws, dataset):
    provider, sent = stub()
    with TestClient(create_app(ws.home, provider), base_url="http://localhost") as client:
        data = {"mode": "live", "question": "收入求和", "dataset": dataset["id"]}
        assert client.post("/api/ask", json=data, headers={"x-workbench": "1"}).status_code == 400
        assert "TEST-KEY" not in client.get("/api/status").text
    for q in ("自定义保密去重", "邮箱有哪些", "删除表", "读取其他表"):
        assert run(ws, dataset, provider, q)["status"] == "blocked"
    assert sent == []


def test_model_scope_and_budget(job):
    assert not Config("http://example.test/v1", "a", "key").ready
    assert not Config("https://user:pass@service.invalid", "m", "k").ready
    assert not Config("https://example.test/v1", "a").ready
    assert Config("http://127.0.0.1:10000/v1", "a").ready
    assert "13800000000" not in redact("2026-12-14 13800000000")
    assert "2026-12-14" in redact("2026-12-14 13800000000")
    p, sent = stub()
    job.tokens = 39999
    with pytest.raises(BudgetExceeded):
        p.call(job, "test", "test", {}, Plan, {})
    job.tokens = 0
    job.calls = 12
    with pytest.raises(BudgetExceeded):
        p.call(job, "test", "test", {}, Plan, {})
    assert sent == []


def test_glm_53_flash_requests_json_with_light_reasoning(job):
    def handle(req):
        assert req.url == httpx.URL("https://open.bigmodel.cn/api/paas/v4/chat/completions")
        body = json.loads(req.content)
        assert body["reasoning_effort"] == "low"
        assert body["response_format"] == {"type": "json_object"}
        assert body["max_tokens"] == 900
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"text":"已核实","refs":["E1"]}'}}]}
        )

    model = Provider(
        Config("https://open.bigmodel.cn/api/paas/v4", "glm-5.3-flash", "TEST-KEY"),
        httpx.MockTransport(handle),
    )
    result = model.call(job, "Analysis", "返回 JSON", {}, Interpretation, {})
    assert result.refs == ["E1"]
