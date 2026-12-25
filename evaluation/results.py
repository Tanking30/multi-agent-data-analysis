"""Create a portable Chinese scorecard from the recorded runs."""

import json
from html import escape

from studio.storage import ROOT

LABELS = {
    "A": "单一协调者，依次调用工具",
    "B": "多角色并行，无独立返工",
    "C": "多角色并行，独立审核与局部返工",
}


def fraction(s):
    return f"{s['pass']}/{s['n']}" if s["n"] else "—"


def table(cols, rows, reports=None):
    head = "".join(f"<th>{escape(str(c))}</th>" for c in cols)
    body = ""
    for row in rows:
        cells = [escape(str(c)) for c in row]
        code = cells[0]
        if reports and code in reports:
            cells[0] = (
                f'<a href="reports/{code}.html">{code}</a>　<a href="reports/{code}.csv" download>CSV</a>'
            )
        body += "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"
    return f"<section><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></section>"


def timing(stats):
    if not stats["n"]:
        return "—"
    return f"{stats['p50_ms'] / 1000:.3f} / {stats['p95_ms'] / 1000:.3f} 秒"


def write_report(folder):
    from .compare import summary

    data = json.loads((folder / "summary.json").read_text(encoding="utf8"))
    rows = [json.loads(line) for line in (folder / "runs.jsonl").read_text(encoding="utf8").splitlines()]
    if len({(x["variant"], x["case"], x["trial"]) for x in rows}) != 270 or len(rows) != 270:
        raise ValueError("请等三轮完整运行结束。")
    stats = data["variants"] = {k: summary([x for x in rows if x["variant"] == k]) for k in LABELS}
    (folder / "summary.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf8")
    offline = data["mode"] == "offline"
    title = "多 Agent 分析工作台 · " + ("离线对照" if offline else "模型对照")
    intro = (
        "中文问题按本地规则解析，查询、分解、复核与工单使用工作台的实际代码。固定故障专门检验恢复分支，不能据此推断真实模型准确率。"
        if offline
        else "评估使用 "
        + str(data["model"])
        + " 的实时返回。F06 至 F10 使用真实问题边界，不注入模拟故障。建议人工复核业务语义。"
    )
    html = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>
body{max-width:1090px;padding:36px 24px 80px;margin:auto;color:#172a4b;font:15px/1.75 "Microsoft YaHei",sans-serif}
header{border-top:4px solid #285bc8;padding-top:24px}h1,h2{line-height:1.35;margin:7px 0 15px}
h2{font-size:20px;margin-top:36px}b,summary{color:#214fb9}p,small{color:#566683}small{font-size:13px}
section{overflow:auto}table{border-collapse:collapse;width:100%;text-align:left;font-size:14px;font-variant-numeric:tabular-nums}
th,td{padding:11px 12px;border-bottom:1px solid #dde5f1;vertical-align:top}th{background:#eff4fb;white-space:nowrap}
tbody tr:hover{background:#f4f8ff}td:first-child{font-weight:bold;color:#1542b2}
summary{cursor:pointer}details{margin:12px 0;padding:12px 0;border-top:1px solid #ddd}a{color:#2656c4}
@media print{body{font-size:13px}tr{break-inside:avoid}}
</style>""",
        f"<title>{title}</title><header><small>30 题 × 3 次 × 3 组　·　{escape(data['started'][:10])} UTC</small>",
        f"<h1>{title}</h1><p>{escape(intro)}</p></header>",
        "<h2>结果与流程</h2>",
        table(
            ["组别", "执行方式", "答案和终态", "含流程要求", "三次均通过", "通用", "诊断", "异常与拒答"],
            [
                [
                    k,
                    LABELS[k],
                    f"{s['answer_pass']}/{s['n']}",
                    fraction(s),
                    f"{s['all_repeats_pass']}/30",
                    *(fraction(s["by_category"][t]) for t in "GDF"),
                ]
                for k, s in stats.items()
            ],
        ),
        "<p>每组使用相同的快照、题目、权限和预算。基础校验和工单防重始终开启。先核对标准答案、证据、状态和实际工单，再检查分支路由、局部重查、返工及重复执行。后四列按完整流程口径计分。</p>",
        "<h2>恢复、代价与延迟</h2>",
        table(
            [
                "组别",
                "可恢复故障",
                "正确降级含复查",
                "路由正确",
                "工单错误",
                "重复步骤",
                "二次步骤",
                "模型调用",
                "Token",
            ],
            [
                [
                    k,
                    fraction(s["recovery"]),
                    fraction(s["degradation"]),
                    fraction(s["routing"]),
                    s["ticket_errors"],
                    s["duplicates"],
                    s["retries"],
                    s["calls"],
                    s["tokens"],
                ]
                for k, s in stats.items()
            ],
        ),
        "<p>二次步骤包括再次核对和审核。重复步骤指同一任务、同一次尝试被多次合并。未配置模型费率，不估算费用。Token 缺失时采用预算估计并在记录中标注。</p>",
        table(
            [
                "组别",
                "全请求 P50 / P95",
                "简单查询 P50 / P95",
                "综合分析 P50 / P95",
                "SQL P50 / P95",
                "首状态 P95",
            ],
            [
                [
                    k,
                    timing(s["latency"]),
                    timing(s["simple"]),
                    timing(s["complex"]),
                    timing(s["sql"]),
                    str(s["first_status"]["p95_ms"]) + " ms",
                ]
                for k, s in stats.items()
            ],
        ),
        "<p>"
        + escape(data["scope"])
        + " SQL 按查询步骤累计，含并行分支与支付流水复算。长短任务按是否进入分析解读步骤划分，澄清和拒答计入全请求。三轮轮换执行顺序。两种对照方案仍保留程序校验，未通过的解释会被拦截。</p>",
    ]
    if offline:
        html.append(
            "<p>F06 模拟渠道快照少 100 人，复查可以恢复。F07 复查后仍有差异。F08 模拟渠道超时。F09 插入与访客数据冲突的解释。F10 在计划阶段将华东改成华南。固定输入只能检验代码路径，无法测量所有开放式问题上的泛化能力。</p>"
        )
    detail = []
    for case in sorted({r["case"] for r in rows}):
        run = [r for r in rows if r["case"] == case]
        example = run[0]["expected"]
        values = []
        for key in LABELS:
            subset = [r for r in run if r["variant"] == key]
            errors = sorted({e for r in subset for e in r["errors"]})
            values.append(f"{sum(r['passed'] for r in subset)}/3 " + ("、".join(errors) if errors else ""))
        detail.append([case, example["question"], example["fault"] or "—", example["status"], *values])
    reports = {x["case"] for x in rows if x.get("exported")}
    html += [
        "<h2>逐题核对</h2>",
        "<p>点击题号可查看 C 组第一轮的原始分析报告，旁边可下载结果表。保留部分完成的报告。拒答和待澄清任务没有结果表。</p>"
        if reports
        else "",
        table(["题号", "原始问题", "演练", "预期状态", "A", "B", "C"], detail, reports),
        "<p>原始结果见同目录的 runs.jsonl。逐条记录输入、标准答案、运行编号、实际 SQL、步骤、证据、耗时及工单数量。汇总见 summary.json。</p></html>",
    ]
    (folder / "index.html").write_text("\n".join(html), encoding="utf8")


if __name__ == "__main__":
    write_report(ROOT / "test-results" / "offline")
