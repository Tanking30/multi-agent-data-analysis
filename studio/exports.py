"""Self-contained exports derived solely from the stored version, never a re-query."""

import csv
import io
import json
import re
from html import escape

from .reports import fmt
from .storage import UserError


def safe_cell(x):
    if x is None:
        return ""
    value = str(x)
    if re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        return value
    if value.startswith(("\t", "\n", "\r")) or value.lstrip().startswith(
        ("=", "+", "-", "@", "＝", "＋", "－", "＠")
    ):
        return "'" + value
    return value


def _context(run, ds):
    r = run["result"]
    p = r["plan"]
    limits = [c["text"] for c in r["claims"] if c["kind"] == "limit"]
    return {
        "数据集": ds["name"],
        "快照": ds["id"],
        "版本": f"v{ds['version']}",
        "运行编号": run["id"],
        "生成时间": run["created"],
        "工作模式": "离线" if run["mode"] == "offline" else "真实模型",
        "状态": "部分完成" if run["status"] == "partial" else "已核验",
        "时间范围": f"{p['start']} 至 {p['end']}" if p["start"] else "全部期间",
        "对比基期": " 至 ".join(r["periods"][0]) if p["compare"] and r.get("periods") else "未对比",
        "分组": p["group"] or {"day": "日", "week": "自然周", "month": "自然月"}.get(p["grain"], "无"),
        "数据覆盖": (
            f"{ds['start']} 至 {ds['end']} · {ds['confirmed_by']}" if ds["confirmed"] else "完整性未知"
        ),
        "时区": ds["zone"],
        "筛选": "、".join(f"{k}={v}" for k, v in p["filters"].items()) or "全部",
        "主指标": r["kpis"][0]["label"],
        **(
            {"分析任务": r["title"], "观察或预测天数": p.get("horizon") or "按指标口径"}
            if p["metric"] == "business"
            else {}
        ),
        "单位": r["kpis"][0]["unit"],
        "口径": " | ".join(d["title"] + " " + d["text"] for d in r["docs"]),
        "数据限制": " ".join(limits),
        "模拟工单": r["ticket"].get("number", "") + " " + r["ticket"]["reason"],
    }


def csv_report(run, ds):
    """One rectangular UTF-8 CSV, including all aggregate tables and their original headings."""
    r = run["result"]
    meta = _context(run, ds)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    headers = list(dict.fromkeys(k for t in r["tables"] for k in t["columns"]))
    writer.writerow([safe_cell(v) for v in ["结果表", *headers, *meta.keys()]])
    for t in r["tables"]:
        for values in t["rows"]:
            fields = dict(zip(t["columns"], values, strict=False))
            writer.writerow(
                [safe_cell(x) for x in [t["title"], *(fields.get(k) for k in headers), *meta.values()]]
            )
    return out.getvalue().encode("utf-8-sig")


def h(value):
    return "—" if value is None else escape(str(value))


def svg(c):
    labels, series = c["labels"], c["series"]
    if not labels:
        return ""
    if c["type"] == "heatmap":
        cells = [
            f"<h3>{h(c['title'])}</h3><small>深色表示较高留存率，横线表示观察期未满。</small>",
            f"<section><table><tr><th>{h(c['group'] or '注册日')}</th>",
        ]
        cells.extend(f"<th>{h(s['name'])}</th>" for s in series)
        cells.append("</tr>")
        for i, label in enumerate(labels):
            cells.append(f"<tr><th>{h(label)}</th>")
            for s in series:
                v = s["values"][i]
                if v is None:
                    cells.append("<td>—</td>")
                else:
                    color = "white" if float(v) > 61 else "#102c56"
                    cells.append(
                        f'<td style="background:hsl(218,72%,{97 - float(v) * 0.61}%);color:{color}">{h(fmt(v, "%"))}</td>'
                    )
            cells.append("</tr>")
        return "".join(cells) + "</table></section>"
    n = len(labels)
    width = 820

    def x(i):
        return 62 + 720 * (i + 0.5) / n

    bars = []
    numbers = [0]
    for j, one in enumerate(series):
        total = 0
        for i, raw in enumerate(one["values"]):
            if raw is None:
                continue
            val = float(raw)
            bottom = total if c["type"] == "waterfall" and 0 < i < n - 1 else 0
            total = bottom + val
            numbers.extend([bottom, total])
            bars.append((j, i, bottom, total, raw))
    lo, hi = min(numbers), max(numbers)

    def y(value):
        return 203 - (value - lo) * 170 / (hi - lo or 1)

    colors = ("#1866cb", "#0d9285", "#b76f12", "#804bb8", "#ce496d", "#217e9e", "#6a8621", "#8e583e")
    shapes = [f'<line x1="58" x2="786" y1="{y(0)}" y2="{y(0)}" stroke="#b7c6d8"/>']
    last = {}
    for j, i, a, b, raw in bars:
        color = colors[j % len(colors)]
        title = h(f"{labels[i]} · {series[j]['name']} · {fmt(raw, c['unit'])}")
        if c["type"] == "line":
            if last.get(j, (-2,))[0] == i - 1:
                shapes.append(
                    f'<line x1="{x(i - 1)}" y1="{last[j][1]}" x2="{x(i)}" y2="{y(b)}" stroke="{color}" stroke-width="2"/>'
                )
            last[j] = i, y(b)
            shapes.append(
                f'<circle cx="{x(i)}" cy="{y(b)}" r="3" fill="{color}"><title>{title}</title></circle>'
            )
        else:
            step = min(86, 540 / n) / len(series)
            cx = x(i) + step * (j - len(series) / 2)
            if c["type"] == "waterfall" and i not in (0, n - 1):
                color = "#cf573a" if b < a else colors[1]
            shapes.append(
                f'<rect x="{cx}" y="{min(y(a), y(b))}" width="{step * 0.93}" height="{max(0.6, abs(y(b) - y(a)))}" fill="{color}"><title>{title}</title></rect>'
            )
        if n <= 6 and len(series) == 1:
            shapes.append(f'<text x="{x(i)}" y="{min(y(a), y(b)) - 8}">{h(fmt(raw, c["unit"]))}</text>')
    for i, label in enumerate(labels):
        if i % max(1, (n + 6) // 7) == 0:
            shapes.append(f'<text x="{x(i)}" y="228">{h(str(label)[:12])}</text>')
    legend = "　".join(
        f'<span style="color:{colors[j % len(colors)]}">● {h(v["name"])}</span>' for j, v in enumerate(series)
    )
    return (
        f"<h3>{h(c['title'])} <small>{h(c['unit'])}</small></h3>{legend}"
        f'<svg viewBox="0 0 {width} 244" style="width:100%;font-size:12px;text-anchor:middle">{"".join(shapes)}</svg>'
    )


def html_report(run, ds):
    r = run["result"]
    meta = _context(run, ds)
    s = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>body{margin:4% auto;padding:0 24px;max-width:940px;color:#15283e;font:16px/1.75 "Microsoft YaHei",sans-serif}
h1{margin:0}h2{font-size:21px;margin:32px 0 8px;border-bottom:1px solid #dadfe9}
h3{margin-bottom:0}small,dt{color:#5d6b7a}strong{color:#1455af}dl{display:grid;grid-template-columns:100px auto}
dd{margin:0;overflow-wrap:anywhere}pre{font-size:13px;background:#f4f7fa;padding:16px;white-space:pre-wrap;word-break:break-word}
section{overflow:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{padding:8px;text-align:right;border-bottom:1px solid #dce3ed;white-space:nowrap}td:first-child,th:first-child{text-align:left}
th{color:#41556d;background:#f4f7fa}svg{display:block}p{overflow-wrap:anywhere}.limit{color:#92522b}
@media print{svg,table{break-inside:avoid}body{font-size:13px}}</style>""",
        f"<title>{h(r['title'])}</title><body><small>{h(meta['工作模式'])} · {h(meta['状态'])} · {h(ds['name'])}</small>",
        f"<h1>{h(r['title'])}</h1><p>{h(run['question'])}</p>",
    ]
    for c in r["claims"]:
        refs = " ".join(f'<a href="#{h(ref)}">{h(ref)}</a>' for ref in c["refs"])
        s.append(f'<p class="{h(c["kind"])}">{h(c["text"])} <small>{refs}</small></p>')
    for c in r["charts"]:
        s.append(svg(c))
    for t in r["tables"]:
        s.append(
            f"<h2>{h(t['title'])}</h2><section><table><tr>"
            + "".join(f"<th>{h(v)}</th>" for v in t["columns"])
            + "</tr>"
        )
        for row in t["rows"]:
            s.append("<tr>" + "".join(f"<td>{h(v)}</td>" for v in row) + "</tr>")
        s.append("</table></section>")
    s.append(
        "<h2>数据与口径</h2><dl>"
        + "".join(f"<dt>{h(k)}</dt><dd>{h(v)}</dd>" for k, v in meta.items())
        + "</dl>"
    )
    s.append("<h2>证据索引</h2>")
    for e in r["evidence"]:
        payload = json.dumps(
            {k: v for k, v in e.items() if k not in {"id", "title", "detail"}}, indent=2, ensure_ascii=False
        )
        s.append(
            f'<h3 id="{h(e["id"])}">{h(e["id"])} · {h(e["title"])}</h3><p>{h(e["detail"])}</p><pre>{h(payload)}</pre>'
        )
    return "\n".join(s) + "</body></html>"


def export(ws, run_id, file_type):
    run = ws.run(run_id)
    if (
        run["kind"] != "analysis"
        or run["status"] not in ("done", "partial")
        or not (run["result"] or {}).get("kpis")
    ):
        raise UserError("该分析没有可导出的核验结果。")
    ds = ws.dataset(run["dataset"])
    return csv_report(run, ds) if file_type == "csv" else html_report(run, ds)
