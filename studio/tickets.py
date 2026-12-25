"""Local-only incident records. The model cannot invoke this module."""

import json
import sqlite3
from decimal import Decimal as D

from .metrics import ticket_eligible
from .storage import encode, key, now

RULE = "paid_gmv_drop_gt_10_v1"


def _number(n):
    return f"SIM-{n:05d}"


def receipt(ws, business_key):
    with ws.connect() as db:
        found = db.execute(
            "SELECT number, state FROM tickets WHERE business_key=?", (business_key,)
        ).fetchone()
    if not found:
        return {"status": "pending", "key": business_key, "reason": "未查到回执。请稍后按原业务键再核对。"}
    return dict(
        status="recovered",
        number=_number(found[0]),
        key=business_key,
        reason="按原业务键核对成功，已关联本地模拟工单。",
    )


def _persist(ws, run, business_key, mode, data, eligible):
    stamp = now()
    with ws.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        found = db.execute("SELECT * FROM tickets WHERE business_key=?", (business_key,)).fetchone()
        if found is None:
            if not eligible:
                return dict(status="none", reason="降幅未严格超过 10%，不创建模拟工单。")
            number = db.execute("SELECT COALESCE(MAX(number),0)+1 FROM tickets").fetchone()[0]
            db.execute(
                "INSERT INTO tickets VALUES (?,?,?,?,?,?,?)",
                (business_key, number, mode, "open", stamp, stamp, encode(data)),
            )
            status = "created"
        else:
            number = found["number"]
            status = "reused"
            last = json.loads(found["data"])
            if data["version"] >= last["version"]:
                state = "open" if eligible else "revised"
                db.execute(
                    "UPDATE tickets SET state=?, updated=?, data=? WHERE business_key=?",
                    (state, stamp, encode(data), business_key),
                )
            if not eligible or (data["version"] < last["version"] and found["state"] == "revised"):
                status = "revised"
        db.execute(
            "INSERT OR IGNORE INTO ticket_events VALUES (?,?,?,?)", (run, business_key, stamp, encode(data))
        )
        reason = {
            "created": "降幅严格超过 10%，已自动创建本地模拟工单。",
            "reused": "同一异常已存在，复用原模拟工单。",
            "revised": "数据已修订，原模拟工单保留，待复核。",
        }[status]
        return dict(status=status, number=_number(number), key=business_key, reason=reason)


def apply_rule(ws, run, ds, p, mode, sales, limited, fault=""):
    if not (
        ds["kind"] == "payment"
        and ds["confirmed"]
        and p.metric == "paid"
        and p.compare
        and not p.grain
        and len(sales) == 2
    ):
        return dict(status="na", reason="仅对经核实的两期支付 GMV 比较或诊断判定。")
    before, after = (part["cents"] for part in sales)
    if before <= 0 or after < 0:
        return dict(status="none", reason="基期非正或本期金额无效，无法判定环比降幅。")
    periods = [[str(a), str(b)] for a, b in p.periods()]
    identity = dict(
        mode=mode,
        dataset=ds["family"],
        rule=RULE,
        currency=ds["currency"],
        filters={k: v.strip() for k, v in p.filters.items()},
        zone=ds["zone"],
        periods=periods,
        success=ds["success_value"],
    )
    ident = key(identity)
    eligible = ticket_eligible(before, after)
    region = p.filters.get(ds["mapping"]["region"], "全部地区")
    data = dict(
        title=f"{region}支付 GMV 异动",
        run=run,
        snapshot=ds["id"],
        dataset=ds["name"],
        version=ds["version"],
        periods=periods,
        before=before,
        after=after,
        drop=D(before - after) * 100 / before,
        currency=ds["currency"],
        filters=p.filters,
        rule=RULE,
        verified=["E1", "E2"],
        next="渠道尚未核实，请先核对明细。" if limited else "请核对支付人数与人均支付金额变化。",
    )
    try:
        if eligible and fault == "before_write":
            previous = receipt(ws, ident)
            if previous["status"] == "recovered":
                return previous
        result = _persist(ws, run, ident, mode, data, eligible)
        if eligible and fault == "unconfirmed":
            return dict(status="pending", key=ident, reason="模拟回执超时，结果待核对。不会重复提交。")
        if eligible and fault == "receipt_lost":
            result = receipt(ws, ident)
        return result
    except sqlite3.Error:
        return dict(status="pending", key=ident, reason="无法确认工单写入结果，请按原业务键核对。")


def list_tickets(ws):
    with ws.connect() as db:
        rows = db.execute("SELECT * FROM tickets ORDER BY updated DESC, number DESC").fetchall()
        events = db.execute("SELECT * FROM ticket_events ORDER BY rowid DESC").fetchall()
    grouped = {}
    for event in events:
        grouped.setdefault(event["business_key"], []).append(
            {"run": event["run"], "at": event["created"], **json.loads(event["data"])}
        )
    return [
        dict(
            number=_number(row["number"]),
            mode=row["mode"],
            state=row["state"],
            created=row["created"],
            updated=row["updated"],
            events=grouped.get(row["business_key"], []),
            **json.loads(row["data"]),
        )
        for row in rows
    ]
