"""Run the PRD's fixed A/B/C evaluation without touching desktop analysis history."""

import argparse
import json
import math
import platform
import tempfile
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D
from statistics import median
from time import perf_counter

from studio.catalog import demo
from studio.exports import export
from studio.provider import Config, Provider
from studio.storage import ROOT, Workspace, UserError, encode, now
from studio.tasks import Job
from studio.tickets import list_tickets
from studio.workflow import Question, execute

from .cases import CASES, LIVE_BOUNDARIES


def assess(case, run, tickets):
    errors = []
    r = run.get("result") or {}
    steps = [e["task"] for e in run["trace"]]
    counts = Counter(steps)
    claims = r.get("claims", [])
    answer = " ".join(c["text"] for c in claims) + " " + run["progress"]
    if run["status"] != case.status:
        errors.append("终态")
    if case.contains and case.contains not in answer:
        errors.append("关键信息")
    if case.status in ("blocked", "clarify"):
        if any(k in steps for k in ("query", "sales", "channels")) or r.get("kpis"):
            errors.append("不应执行查询")
    else:
        cards = r.get("kpis", [])
        values = [D(str(k["value"])) if k["value"] is not None else None for k in cards]
        if values[: len(case.values)] != list(map(D, case.values)):
            errors.append("指标值")
        if case.before and (
            not cards or cards[0]["before"] is None or D(cards[0]["before"]) != D(case.before)
        ):
            errors.append("基期")
        if case.ranking:
            chart = (r.get("charts") or [{}])[0]
            labels = chart.get("labels", [])
            data = (chart.get("series") or [{"values": []}])[-1]["values"]
            pairs = [(k, D(v) if v is not None else None) for k, v in zip(labels, data, strict=False)]
            if pairs != [(k, D(v)) for k, v in case.ranking]:
                errors.append("分组结果")
        if case.effects:
            effects = r.get("effects", {})
            if any(
                abs(D(str(effects.get(k, -999))) - D(str(v))) > D(".01")
                for k, v in zip(("mix", "within"), case.effects, strict=False)
            ):
                errors.append("贡献拆解")
        if case.status == "partial" and ("effects" in r or "渠道结构贡献" in answer):
            errors.append("发布了未验证的贡献")
        if case.source in ("mix", "within", "both") and "华东" in case.question:
            if r.get("plan", {}).get("filters") != {"地区": "华东"}:
                errors.append("地区")
        ids = {x["id"] for x in r.get("evidence", [])}
        if not claims or any(not x["refs"] or set(x["refs"]) - ids for x in claims) or "E1" not in ids:
            errors.append("证据")
        if any(k in answer for k in ("曝光下降", "访客下降导致", "已证实竞争")):
            errors.append("越界解释")
        if case.fault in ("recheck", "timeout", "conflict") and (
            counts["sales"] != 1 or counts["channels"] != 2
        ):
            errors.append("局部恢复")
        if case.fault == "wrong_region" and (counts["plan"] != 2 or counts["sales"] != 1):
            errors.append("地区纠错")
        if case.fault == "hallucination" and counts["interpret"] != 2:
            errors.append("解读纠错")
    receipt = r.get("ticket", {}).get("number")
    if (
        len(tickets) != int(case.ticket)
        or bool(receipt) != case.ticket
        or (tickets and tickets[0]["number"] != receipt)
    ):
        errors.append("工单")
    return errors


def evaluate(store, ds, case, variant, provider, mode):
    req = Question(
        dataset=ds["id"], question=case.question, fault=case.fault, mode=mode, consent=mode == "live"
    )
    start = perf_counter()
    ident = store.start("analysis", dataset=ds["id"], question=req.question, mode=mode)
    job = Job(store, ident, "analysis")
    job.progress("开始")
    first = perf_counter()
    try:
        r = execute(job, req, provider, variant)
        job.finish(r["status"], r["message"], r)
    except UserError as err:
        job.finish("failed", str(err))
    except Exception as err:
        job.finish("failed", type(err).__name__)
    run = store.run(ident)
    duration = perf_counter() - start
    tickets = list_tickets(store)
    trace = run["trace"]
    errors = assess(case, run, tickets)
    keys = [(s["task"], s["attempt"]) for s in trace]
    actual = [s["task"] for s in trace if s["task"] in ("sales", "channels", "query")]
    expected = []
    if case.values:
        if case.source in ("retail", "taxi"):
            expected = ["query"]
        elif case.before:
            expected = ["sales", "channels"]
        else:
            expected = ["sales"]
    if set(expected) != set(actual):
        errors.append("路由")
    if len(set(keys)) != len(keys):
        errors.append("重复步骤")
    return dict(
        case=case.id,
        variant=variant,
        passed=not errors,
        errors=errors,
        ms=round(duration * 1000, 2),
        first_ms=round((first - start) * 1000, 2),
        sql_ms=round(sum(s["ms"] for s in trace if s["role"] == "SQL"), 2),
        tools=job.tools,
        model_calls=job.calls,
        tokens=job.tokens,
        estimates=any(s["meta"].get("estimated") for s in trace),
        retry=sum(s["attempt"] > 1 for s in trace),
        ticket_count=len(tickets),
        expected=asdict(case),
        record=run,
    )


def times(items, key="ms"):
    values = sorted(r[key] for r in items)
    return (
        {
            "n": len(values),
            "p50_ms": round(median(values), 2),
            "p95_ms": values[math.ceil(0.95 * len(values)) - 1],
            "max_ms": values[-1],
        }
        if values
        else {"n": 0}
    )


def summary(rows):
    def score(part):
        return {"pass": sum(x["passed"] for x in part), "n": len(part)}

    process_only = {"局部恢复", "地区纠错", "解读纠错", "路由", "重复步骤"}
    scores = {i: score([x for x in rows if x["case"].startswith(i)]) for i in "GDF"}
    task_pass = sum(not (set(x["errors"]) - process_only) for x in rows)
    cases = {x["case"] for x in rows}
    simple = [
        r
        for r in rows
        if r["expected"]["values"] and "interpret" not in {s["task"] for s in r["record"]["trace"]}
    ]
    complex_runs = [r for r in rows if "interpret" in {s["task"] for s in r["record"]["trace"]}]
    return {
        **score(rows),
        "answer_pass": task_pass,
        "by_category": scores,
        "all_repeats_pass": sum(all(x["passed"] for x in rows if x["case"] == c) for c in cases),
        "questions": len(cases),
        "incomplete": dict(Counter(x["case"] for x in rows if not x["passed"])),
        "latency": times(rows),
        "first_status": times(rows, "first_ms"),
        "simple": times(simple),
        "complex": times(complex_runs),
        "sql": times(rows, "sql_ms"),
        "recovery": score(
            [x for x in rows if x["expected"]["fault"] in ("recheck", "wrong_region", "hallucination")]
        ),
        "degradation": score([x for x in rows if x["expected"]["fault"] in ("conflict", "timeout")]),
        "routing": score([{**x, "passed": "路由" not in x["errors"]} for x in rows]),
        "duplicates": sum("重复步骤" in x["errors"] for x in rows),
        "ticket_errors": sum("工单" in x["errors"] for x in rows),
        "outcomes": dict(Counter(x["record"]["status"] for x in rows)),
        "retries": sum(x["retry"] for x in rows),
        "tokens": sum(x["tokens"] for x in rows),
        "estimated_tokens_included": any(x["estimates"] for x in rows),
        "calls": sum(x["model_calls"] for x in rows),
        "cost": None,
    }


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--live", action="store_true", help="显式同意向已配置服务发送验收问题、字段与聚合证据，可能收费"
    )
    args = cli.parse_args()
    provider = Provider(Config.load() if args.live else Config())
    if args.live and not provider.cfg.ready:
        cli.error("请先在本机 .env 配置模型。")
    mode = "live" if args.live else "offline"
    cases = CASES[:25] + LIVE_BOUNDARIES if args.live else CASES
    folder = ROOT / "test-results" / mode
    folder.mkdir(parents=True, exist_ok=True)
    temp = ROOT / ".runtime"
    temp.mkdir(exist_ok=True)
    report = dict(
        started=now(),
        mode=mode,
        python=platform.python_version(),
        model=provider.cfg.model or None,
        scope="本机后端创建任务至读取持久化终态，含失败和重试，不含浏览器、数据导入或人工等待。",
        variants={},
    )
    with tempfile.TemporaryDirectory(dir=temp, prefix="compare-") as home:
        ws = Workspace(home)
        sets = {}
        for name in sorted({case.source for case in cases}):
            job = Job(ws, ws.start("scan"), "scan")
            sets[name] = demo(job, name)["dataset"]
            job.finish("done", "完成")
        report["snapshots"] = {
            k: {"id": v["id"], "rows": v["rows"], "version": v["version"]} for k, v in sets.items()
        }
        all_rows = {v: [] for v in "ABC"}
        with (folder / "runs.jsonl").open("w", encoding="utf8") as out:
            for trial, order in enumerate(("ABC", "BCA", "CAB"), 1):
                for variant in order:
                    for case in cases:
                        # Independent metadata, tickets and runs. Only immutable snapshots are reused.
                        dataset = sets[case.source]
                        workspace = Workspace(ws.home / f"{trial}-{variant}-{case.id}")
                        workspace.tables = ws.tables
                        with workspace.connect() as db:
                            db.execute(
                                "INSERT INTO datasets VALUES(?,?,?,?,?)",
                                (
                                    dataset["id"],
                                    dataset["family"],
                                    dataset["version"],
                                    dataset["created"],
                                    encode(dataset),
                                ),
                            )
                        row = evaluate(workspace, dataset, case, variant, provider, mode)
                        row["trial"] = trial
                        # Keep the first full-system run, including partial results. Never select by score.
                        if trial == 1 and variant == "C" and (row["record"]["result"] or {}).get("kpis"):
                            reports = folder / "reports"
                            reports.mkdir(exist_ok=True)
                            ident = row["record"]["id"]
                            (reports / f"{case.id}.html").write_text(
                                export(workspace, ident, "html"), encoding="utf8"
                            )
                            (reports / f"{case.id}.csv").write_bytes(export(workspace, ident, "csv"))
                            row["exported"] = True
                        out.write(encode(row) + "\n")
                        out.flush()
                        all_rows[variant].append(row)
                        if not row["passed"]:
                            print(trial, variant, case.id, row["errors"], row["record"]["status"], flush=True)
                    report["variants"][variant] = summary(all_rows[variant])
                    report["updated"] = now()
                    (folder / "summary.json").write_text(
                        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
                    )
                    print(
                        trial,
                        variant,
                        report["variants"][variant]["pass"],
                        "/",
                        len(all_rows[variant]),
                        flush=True,
                    )
    from .results import write_report

    write_report(folder)
    c = report["variants"]["C"]
    if c["pass"] < (81 if args.live else 90) or c["all_repeats_pass"] < (24 if args.live else 30):
        raise SystemExit("完整方案未达到验收线，请检查 runs.jsonl 的实际错误。")


if __name__ == "__main__":
    main()
