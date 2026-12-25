"""LangGraph coordination with bounded feedback, evidence checks and local side effects."""

import re
from typing import Literal, TypedDict

import duckdb
from langgraph.graph import StateGraph, START, END
from pydantic import Field

from .catalog import Strict, retrieve
from .business_sql import Query, checked_report
from .churn import churn
from .customer_value import customer
from .growth import growth
from .marketing import ads, experiment
from .sales import sales as sales_analysis
from .semantic import AD_METRICS, METRICS, SALES_METRICS, VALUE_METRICS
from .payment import discrepancy, payment_report
from .planning import PAYMENT_METRICS, Clarify, Unsupported, Plan, parse, validate, guard_question
from .provider import (
    PROMPT_VERSION,
    InvalidResponse,
    Provider,
    Config,
    judge,
    plan_with_model,
    propose,
    redact,
)
from .queries import channel_counts, payment_totals, query_table
from .reports import general_report, claim
from .storage import UserError
from .tasks import Job, BudgetExceeded
from .tickets import apply_rule


class Question(Strict):
    dataset: str
    question: str = Field(min_length=1, max_length=600)
    parent: str = ""
    mode: Literal["offline", "live"] = "offline"
    consent: bool = False
    plan: Plan | None = None
    fault: Literal[
        "",
        "recheck",
        "conflict",
        "timeout",
        "sales_timeout",
        "format",
        "wrong_region",
        "hallucination",
        "review_timeout",
        "receipt_lost",
        "unconfirmed",
        "before_write",
    ] = ""


class State(TypedDict, total=False):
    job: Job
    ds: dict
    req: Question
    model: Provider
    variant: str
    question: str
    previous: dict
    docs: list
    plan: Plan
    parts: list
    countries: list
    sales: list
    traffic: list
    channel_error: str
    channel_attempt: int
    report: dict
    candidate: dict
    review_error: str
    edit: int
    simple: bool


def live(s):
    return s["req"].mode == "live"


def _checked_plan(s, docs):
    ds, req, job = s["ds"], s["req"], s["job"]
    guard_question(ds, s["question"])
    if req.plan:
        locked = validate(ds, req.plan)
    else:
        try:
            locked = validate(ds, parse(ds, s["question"], s["previous"]))
        except Clarify as exc:
            if not live(s) or exc.choices or "没有识别到" not in str(exc):
                raise
            locked = None
    correction = ""
    for attempt in (1, 2):
        meta = {}

        def choose(attempt=attempt, meta=meta, correction=correction):
            if live(s):
                candidate = plan_with_model(
                    s["model"], job, ds, s["question"], docs, locked, meta, correction
                )
            else:
                candidate = locked.model_copy(deep=True)
            if attempt == 1 and req.fault == "format":
                raise InvalidResponse("limit 必须为整数，已拒绝字符串。")
            if attempt == 1 and req.fault == "wrong_region":
                field = ds["mapping"].get("region", "地区")
                candidate.filters[field] = "华南" if candidate.filters.get(field) != "华南" else "华东"
            if locked and candidate != locked:
                diff = [k for k in locked.model_dump() if getattr(candidate, k) != getattr(locked, k)]
                raise InvalidResponse("计划与已确认条件不符，请只修正 " + "、".join(diff))
            if not locked and candidate.metric in PAYMENT_METRICS:
                raise Clarify("请在条件面板明确确认支付指标、地区和期间。")
            if not locked and candidate.metric == "business":
                raise Clarify("请在条件面板确认业务指标和观察窗口。")
            return validate(ds, candidate)

        try:
            return job.step(
                "plan",
                "Supervisor",
                "确认指标和查询计划" if attempt == 1 else "修正查询条件",
                choose,
                attempt=attempt,
                deps=["definitions"],
                meta=meta,
            )
        except InvalidResponse as exc:
            correction = str(exc)
            if attempt == 2:
                raise


def prepare(s):
    job = s["job"]
    docs = job.step(
        "definitions", "RAG", "检索本版本的指标口径", lambda: retrieve(s["ds"], s["question"]), tool=True
    )
    p = _checked_plan(s, docs)
    if p.metric == "business":
        spec = METRICS[p.field]
        if not any(d["title"] == spec["name"] for d in docs):
            ds = s["ds"]
            docs.insert(
                0,
                dict(
                    title=spec["name"],
                    text=spec["description"],
                    source="业务指标字典",
                    version=ds["version"],
                    score=10,
                    period=[ds["start"], ds["end"]],
                ),
            )
    simple = not (
        p.compare
        or p.diagnose
        or p.group
        or p.grain
        or p.metric in PAYMENT_METRICS | {"costs", "custom", "business"}
    )
    return {"docs": docs, "plan": p, "simple": simple}


def needs_channels(s):
    p = s["plan"]
    return bool(s["ds"]["visits"] and (p.compare or p.metric in {"visitors", "conversion"}))


def route(s):
    p = s["plan"]
    if p.metric not in PAYMENT_METRICS:
        return "table"
    if needs_channels(s) and s["variant"] != "A":
        return ["sales", "channels"]
    return "sales"


def general(s):
    job, ds, p = s["job"], s["ds"], s["plan"]
    if p.metric == "business":

        def aggregate():
            query = Query(job, ds, p)
            if p.field in AD_METRICS:
                ads(query)
            elif p.field in VALUE_METRICS:
                customer(query)
            elif p.field in SALES_METRICS:
                sales_analysis(query)
            elif p.field == "ab":
                experiment(query)
            elif p.field == "churn":
                churn(query)
            else:
                growth(query)
            if not ds["confirmed"]:
                claim(query.report, "limit", "未确认完整覆盖，只统计文件内有记录的期间，不补空白日期。", "E1")
            return query.report

        return {
            "report": job.step(
                "query", "SQL", "汇总" + METRICS[p.field]["name"], aggregate, tool=True, deps=["plan"]
            )
        }
    parts = job.step(
        "query", "SQL", "执行只读聚合", lambda: query_table(job, ds, p), tool=True, deps=["plan"]
    )
    countries = None
    if (
        p.compare
        and p.metric in ("gross", "per_invoice", "invoices")
        and ds["mapping"].get("country")
        and all(x["count"] for x in parts)
    ):
        country_plan = p.model_copy(
            update={"metric": "gross", "group": ds["mapping"]["country"], "grain": ""}
        )
        countries = job.step(
            "by_country",
            "SQL",
            "按客户所在国核对差额",
            lambda: query_table(job, ds, country_plan),
            deps=["query"],
            tool=True,
        )
    return {"parts": parts, "countries": countries}


def sales(s):
    job = s["job"]

    def load():
        if s["req"].fault == "sales_timeout":
            raise TimeoutError
        return payment_totals(job, s["ds"], s["plan"])

    for attempt in (1, 2):
        try:
            data = job.step(
                "sales", "SQL", "查询支付流水并独立复算", load, deps=["plan"], attempt=attempt, tool=True
            )
            break
        except TimeoutError as exc:
            if attempt == 2:
                raise UserError("支付查询两次超时，无法核实支付金额。未建模拟工单。") from exc
    results = {"sales": data}
    if s["variant"] == "A" and needs_channels(s):
        results.update(channels(s))
    return results


def channels(s):
    job = s["job"]
    attempt = s.get("channel_attempt", 0) + 1

    def load():
        fault = s["req"].fault
        if fault == "timeout":
            raise TimeoutError("模拟渠道请求超时")
        data = channel_counts(job, s["ds"], s["plan"], detail=attempt == 2)
        if (fault == "conflict" or (fault == "recheck" and attempt == 1)) and "自然" in data[-1]["counts"]:
            counts = data[-1]["counts"]
            visitors, buyers = counts["自然"]
            counts["自然"] = (visitors, buyers - 100)
            data[-1]["source"] += "（模拟缺少 100 名支付用户）"
        return data

    try:
        value = job.step(
            "channels",
            "SQL",
            "核对访客与渠道" if attempt == 1 else "只重查渠道明细",
            load,
            attempt=attempt,
            deps=["plan"] if attempt == 1 else ["balance"],
            tool=True,
        )
        error = ""
    except TimeoutError:
        value, error = [], "渠道查询超时。"
    except (UserError, duckdb.Error) as exc:
        value, error = [], str(exc) if isinstance(exc, UserError) else "渠道表字段解析错误。"
    return {"traffic": value, "channel_attempt": attempt, "channel_error": error}


def reconcile(s):
    job = s["job"]
    attempt = s.get("channel_attempt", 0)
    if not attempt:
        return {
            "channel_error": "未提供渠道访问表。"
            if s["plan"].diagnose or s["plan"].metric in ("visitors", "conversion")
            else ""
        }
    meta = {}

    def verify():
        reason = s["channel_error"] or discrepancy(s["sales"], s["traffic"])
        meta["check"] = reason or "两期支付人数与渠道合计一致"
        return reason

    reason = job.step(
        "balance",
        "Reviewer" if s["variant"] == "C" else "规则",
        "核对两期支付人数",
        verify,
        attempt=attempt,
        deps=["sales", "channels"],
        meta=meta,
    )
    return {"channel_error": reason}


def after_balance(s):
    if (
        s["channel_error"]
        and s.get("channel_attempt") == 1
        and s["variant"] == "C"
        and s["job"].remaining > 2
    ):
        return "channels"
    return "calculate"


def calculate(s):
    paid = s["plan"].metric in PAYMENT_METRICS

    def run():
        if paid:
            return payment_report(s["ds"], s["plan"], s["sales"], s.get("traffic"), s.get("channel_error"))
        if s["plan"].metric == "business":
            return checked_report(s["report"])
        return general_report(s["ds"], s["plan"], s["parts"], s["countries"])

    deps = (
        (["balance"] if s.get("channel_attempt") else ["sales"])
        if paid
        else (["query", "by_country"] if s.get("countries") else ["query"])
    )
    label = "核对指标、图表和证据" if s["plan"].metric == "business" else "计算指标与变化贡献"
    report = s["job"].step("calc", "Python", label, run, deps=deps, tool=True)
    return {"report": report, "edit": 0}


def analyze(s):
    job, report = s["job"], s["report"]
    meta = {}

    def generate():
        if live(s):
            return propose(
                s["model"], job, s["question"], report["claims"], meta, s.get("review_error", "")
            ).model_dump()
        if not s["edit"] and s["req"].fault == "hallucination":
            return {"text": "访客下降导致支付金额减少。", "refs": ["E3"]}
        item = next((c for c in report["claims"] if c["kind"] == "reason"), report["claims"][0])
        return {"text": item["text"], "refs": item["refs"]}

    try:
        candidate = job.step(
            "interpret",
            "Analysis" if s["variant"] != "A" else "Supervisor",
            "根据审核意见修订" if s["edit"] else "组织有依据的解读",
            generate,
            attempt=s["edit"] + 1,
            deps=["review" if s["edit"] else "calc"],
            meta=meta,
        )
        return {"candidate": candidate, "review_error": ""}
    except UserError as exc:
        return {"candidate": {}, "review_error": str(exc)}


def audit(report, candidate):
    evidence = {e["id"] for e in report["evidence"]}
    if not candidate or not candidate["refs"] or not set(candidate["refs"]).issubset(evidence):
        return "候选解读引用了不存在的证据。"
    originals = " ".join(c["text"] for c in report["claims"] if set(c["refs"]) & set(candidate["refs"]))

    def numbers(t):
        return set(re.findall(r"[-+]?\d+(?:\.\d+)?%?", t.replace(",", "")))

    if numbers(candidate["text"]) - numbers(originals):
        return "解读含有引用证据不支持的数值。"
    visitor = next((e for e in report["evidence"] if e["id"] == "E3"), None)
    if visitor and "基期访客、支付" in visitor["data"]:
        v0, v1 = [
            sum(x[0] for x in visitor["data"][k].values()) for k in ("基期访客、支付", "本期访客、支付")
        ]
        if v1 >= v0 and re.search(
            "访客(?:数量|数|总数|总量)?(?:出现|有所)?(?:下降|减少|下滑)", candidate["text"]
        ):
            return "访客变化方向与两期去重访客数矛盾。"
    if re.search(r"导致|造成|根因是|肯定是|已经建单|已创建工单|https?://", candidate["text"]):
        return "解读包含未经验证的因果、链接或执行结论。"
    if any(not c["refs"] or not set(c["refs"]).issubset(evidence) for c in report["claims"]):
        return "事实与证据编号无法对应。"
    return ""


def review(s):
    job, meta = s["job"], {}

    def verify():
        if s["req"].fault == "review_timeout":
            raise UserError("审核服务不可用。")
        problem = s.get("review_error") or audit(s["report"], s["candidate"])
        if not problem and live(s) and s["variant"] == "C":
            verdict = judge(s["model"], job, s["question"], s["report"]["claims"], s["candidate"], meta)
            if not verdict.passed or verdict.rejected:
                problem = "语义审核未通过，请仅使用已核验的事实与编号。"
        if problem:
            raise InvalidResponse(problem)

    try:
        job.step(
            "review",
            "Reviewer" if s["variant"] == "C" else "规则",
            "逐条核验事实与引用",
            verify,
            deps=["interpret"],
            attempt=s["edit"] + 1,
            meta=meta,
        )
        error, edit = "", s["edit"]
    except UserError as exc:
        error = str(exc)
        edit = s["edit"] + 1
        if isinstance(exc, BudgetExceeded) or s["req"].fault == "review_timeout" or s["variant"] != "C":
            edit = 2
    return {"review_error": error, "edit": edit}


def publish(s):
    r, p, req, job = s["report"], s["plan"], s["req"], s["job"]
    if s.get("review_error"):
        r["status"] = "partial"
        removed = {"E5", "F1", "F2"}
        r["claims"] = [
            c
            for c in r["claims"]
            if c["kind"] in ("fact", "estimate", "limit") and not set(c["refs"]) & removed
        ]
        r["charts"] = [c for c in r["charts"] if c["type"] == "line"]
        r["tables"] = [t for t in r["tables"] if "拆解" not in t["title"] and "贡献" not in t["title"]]
        r["evidence"] = [e for e in r["evidence"] if e["id"] not in removed]
        r.pop("effects", None)
        claim(r, "limit", "未通过完整审核，已保留程序复核的事实。" + s["review_error"], "E1")
    elif live(s) and s.get("candidate"):
        candidate = s["candidate"]
        if not any(c["text"] == candidate["text"] for c in r["claims"]):
            claim(r, "interpretation", candidate["text"], *candidate["refs"])
    periods = [[str(d) if d else None for d in bounds] for bounds in p.periods()]
    r.update(
        periods=periods,
        plan=p.model_dump(mode="json"),
        docs=s["docs"],
        variant=s["variant"],
        fault=req.fault,
        model=s["model"].cfg.model if live(s) else None,
        prompt_version=PROMPT_VERSION,
        tool_version="1",
        message="仅展示已核实的部分" if r["status"] == "partial" else "核验完成",
    )
    with job.guard:
        job.check()
        if p.metric == "paid" and p.compare:
            r["ticket"] = job.step(
                "ticket",
                "规则",
                "判定本地模拟工单",
                lambda: apply_rule(
                    job.ws, job.id, s["ds"], p, req.mode, s["sales"], r["status"] == "partial", req.fault
                ),
                deps=["review"],
                tool=True,
            )
        else:
            r["ticket"] = {"status": "na", "reason": "仅核实后的支付 GMV 环比问题参与判定。"}
        job.finish(r["status"], r["message"], r)
    return {"report": r}


def build_graph():
    g = StateGraph(State)
    for name, fn in [
        ("prepare", prepare),
        ("table", general),
        ("sales", sales),
        ("channels", channels),
        ("balance", reconcile),
        ("calculate", calculate),
        ("analyze", analyze),
        ("review", review),
        ("publish", publish),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "prepare")
    g.add_conditional_edges("prepare", route, ["table", "sales", "channels"])
    g.add_edge("sales", "balance")
    g.add_edge("channels", "balance")
    g.add_conditional_edges("balance", after_balance, ["channels", "calculate"])
    g.add_edge("table", "calculate")
    g.add_conditional_edges(
        "calculate", lambda s: "publish" if s["simple"] else "analyze", ["publish", "analyze"]
    )
    g.add_edge("analyze", "review")
    g.add_conditional_edges(
        "review",
        lambda s: "analyze" if s["review_error"] and s["edit"] < 2 else "publish",
        ["publish", "analyze"],
    )
    g.add_edge("publish", END)
    return g.compile()


GRAPH = build_graph()


def execute(job, req, provider=None, variant="C"):
    ds = job.ws.dataset(req.dataset)
    if req.mode == "live" and not req.consent:
        raise UserError("请先确认发送给模型的数据范围。")
    if req.fault and (req.mode != "offline" or ds["sample"] not in ("mix", "within", "both")):
        raise UserError("故障注入只支持离线合成样例。")
    previous, question = None, req.question
    if req.parent:
        old = job.ws.run(req.parent)
        if old["dataset"] != ds["id"]:
            raise UserError("切换数据集后请发起新问题。")
        previous = (old["result"] or {}).get("plan")
        if old["status"] == "clarify" and not req.plan:
            question = ((old["result"] or {}).get("pending", old["question"]) + "，" + question)[-1200:]
    state = State(
        job=job,
        req=req,
        ds=ds,
        previous=previous,
        question=redact(question),
        variant=variant,
        model=provider or Provider(Config.load()),
    )
    try:
        if not req.plan and re.search(
            r"怎么定义|定义是什么|指标定义|怎么算|如何算|怎么计算|如何计算|计算公式|统计口径|口径说明|口径是什么|什么是|(?:定义|口径)\s*[？?。]?$",
            req.question,
        ):
            guard_question(ds, req.question)
            docs = job.step(
                "definitions", "RAG", "检索本版本的指标口径", lambda: retrieve(ds, req.question), tool=True
            )
            relevant = [doc for doc in docs if doc["score"]]
            return dict(
                status="done",
                definition=True,
                plan=previous,
                docs=relevant or docs,
                message="以下为当前版本的指标定义，未执行数据查询或判定模拟工单。",
            )
        return GRAPH.invoke(state)["report"]
    except Clarify as exc:
        return dict(
            status="clarify", message=str(exc), choices=exc.choices, pending=redact(question), plan=previous
        )
    except Unsupported as exc:
        return dict(status="blocked", message=str(exc), docs=retrieve(ds, question), plan=previous)
    except duckdb.Error as exc:
        raise UserError("查询无法完成，请核对列类型、日期和数值格式，或缩小数据范围。") from exc
