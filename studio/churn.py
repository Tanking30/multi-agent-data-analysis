"""Group-level seven-day inactivity risk, using only matured historical labels."""

from datetime import timedelta
from collections import defaultdict

from .business_sql import display, rate
from .growth import check_people
from .planning import Unsupported
from .reports import claim, chart, fmt, kpi, proof, table


def _fit(rows):
    counts = defaultdict(int)
    hits = defaultdict(int)
    for _, freq, recency, n, lost, _ in rows:
        counts[freq, recency] += n
        hits[freq, recency] += lost
    n, total = sum(counts.values()), sum(hits.values())
    if n < 30 or min(total, n - total) < 5:
        raise Unsupported("历史训练样本不足。至少需要 30 个用户周，且流失和未流失各至少 5 个。")
    base = total / n
    risk = {k: (hits[k] + 10 * base) / (v + 10) for k, v in counts.items()}
    return base, risk, counts


def _brier(rows, risk, base):
    loss = 0.0
    for _, freq, recency, n, k, _ in rows:
        prob = risk.get((freq, recency), base)
        loss += k * (1 - prob) ** 2 + (n - k) * prob**2
    return loss / sum(v[3] for v in rows)


def churn(x):
    p, r = x.p, x.report
    if (p.end - p.start).days + 1 < 63:
        raise Unsupported("流失风险预测需要至少 63 个连续完整自然日，才能分开训练、验证和预测。")
    x.activity()
    x.bounds = (p.end - timedelta(days=62), p.end)
    rows = x.run(
        """, active_days AS (
          SELECT DISTINCT uid, ts::date AS d FROM base WHERE active),
        anchors AS (SELECT i::integer AS lag_weeks, ?::date - (7*i)::integer AS cutoff FROM range(6) AS t(i)),
        windows AS (
          SELECT lag_weeks, uid, count(*) FILTER (WHERE d<=cutoff) AS active_count,
             cutoff - max(d) FILTER (WHERE d<=cutoff) AS gap,
             bool_or(d > cutoff) AS returned
          FROM anchors JOIN active_days ON d BETWEEN cutoff-27 AND cutoff+7
          GROUP BY lag_weeks, cutoff, uid HAVING count(*) FILTER (WHERE d<=cutoff)>0)
        SELECT lag_weeks, CASE WHEN active_count<=2 THEN '1–2 天' WHEN active_count<=6 THEN '3–6 天' ELSE '7 天及以上' END AS frequency,
          CASE WHEN gap<7 THEN '近 7 天活跃' ELSE '近 7 天未活跃' END AS recent, count(*) AS users,
          CASE WHEN lag_weeks>0 THEN count(*) FILTER (WHERE NOT returned) END AS lost,
          count(*) FILTER (WHERE uid IS NULL) AS errors
        FROM windows GROUP BY 1,2,3 ORDER BY 1,2,3""",
        [p.end],
    )
    check_people(sum(row[-1] for row in rows))
    if {v[0] for v in rows} != set(range(6)):
        raise Unsupported("至少一个历史窗口没有活跃用户，请检查活跃事件映射或延长数据覆盖。")
    train = [row for row in rows if row[0] >= 2]
    test = [row for row in rows if row[0] == 1]
    current = [row for row in rows if row[0] == 0]
    if sum(row[3] for row in test) < 10:
        raise Unsupported("最后一周的验证样本不足 10 人，暂不发布流失预测。")
    prior, model, _ = _fit(train)
    score, baseline = _brier(test, model, prior), _brier(test, {}, prior)
    base, risks, counts = _fit(train + test)
    expected = 0
    total = 0
    detail = []
    for _, freq, recent, n, _, _ in current:
        risk = risks.get((freq, recent), base)
        expected += n * risk
        total += n
        detail.append([freq, recent, n, counts[freq, recent], display(risk * 100), display(n * risk)])
    detail.sort(key=lambda row: -row[4])
    proof(
        r,
        "P1",
        "按周留出验证",
        "以期末向前每 7 天截取 28 天活跃特征，后续 7 天未再活跃记 1。前四期训练，第五期仅验证，再用五期重估。分组概率按总体均值平滑，先验权重为 10 个用户周。",
        data={
            "特征最早日期": x.bounds[0],
            "训练用户周": sum(v[3] for v in train),
            "验证用户": sum(v[3] for v in test),
            "验证标签起止": [p.end - timedelta(days=6), p.end],
            "预测标签起止": [p.end + timedelta(days=1), p.end + timedelta(days=7)],
            "Brier": score,
            "全体均值基线": baseline,
        },
    )
    kpi(r, "预计 7 天流失率", "%", display(rate(expected, total)), ref="P1")
    kpi(r, "预计流失人数", "人", round(expected, 1), ref="P1")
    kpi(r, "当前观察用户", "人", total)
    kpi(r, "验证 Brier", "", display(score), ref="P1")
    chart(
        r,
        "未来 7 天未活跃风险",
        "bar",
        "%",
        [f"{v[0]} · {v[1]}" for v in detail],
        [("预测风险", [v[4] for v in detail])],
    )
    table(
        r,
        "流失风险分群",
        ["28 日活跃天数", "近期性", "当前人数", "历史用户周", "预测概率 (%)", "预计流失人数"],
        detail,
    )
    table(
        r,
        "留出周验证",
        ["分群 Brier", "均值基线 Brier", "验证实际流失率 (%)"],
        [
            [
                display(score),
                display(baseline),
                display(rate(sum(v[4] for v in test), sum(v[3] for v in test))),
            ]
        ],
    )
    claim(
        r,
        "estimate",
        f"截至 {p.end}，近 28 天活跃的 {total:,} 人中，未来 7 天预计有 {expected:,.1f} 人不活跃，预计占 {fmt(rate(expected, total), '%')}。",
        "E1",
        "P1",
    )
    claim(
        r,
        "fact",
        f"验证周 Brier 分数为 {score:.4f}，全体均值基线为 {baseline:.4f}，分数越低越好。"
        + ("本次没有优于均值基线。" if score >= baseline else ""),
        "P1",
    )
    claim(
        r,
        "limit",
        "只使用截至期末最近 63 日。按群体历史频次估计，未见分群使用总体均值。同一用户可贡献多个历史窗口。短期不活跃不等同永久流失，验证仅一周，不用于个人判定。",
        "P1",
    )
