from decimal import Decimal

import duckdb
import pytest
from pydantic import ValidationError

from studio.catalog import defaults, save
from studio.combine import Combination, combine
from studio.ingest import scan, stage
from studio.planning import Plan
from studio.queries import query_table
from studio.storage import UserError


def csv(job, name, data):
    path = job.ws.home / (name + ".csv")
    path.write_text(data, encoding="utf-8")
    return scan(job, stage(job.ws, path))["id"]


def test_append_order_mixed_types_and_reuse(job):
    first = csv(job, "一月", "编号,金额,邮箱\n001,20,a@example.test\n001,20,b@example.test")
    path = job.ws.home / "二月.parquet"
    with duckdb.connect() as db:
        db.execute(
            'COPY (SELECT 15 AS "金额", 2 AS "编号", NULL::VARCHAR AS "邮箱") TO ? (FORMAT PARQUET)',
            [str(path)],
        )
    second = scan(job, stage(job.ws, path))["id"]
    spec = Combination(mode="append", tables=[first, second])
    result = combine(job, spec)
    assert result["rows"] == 3
    assert [f["name"] for f in result["fields"]] == ["编号", "金额", "邮箱"]
    assert sorted(result["preview"]) == [["001", "20", "••••"], ["001", "20", "••••"], ["2", "15", None]]
    assert [s["rows"] for s in result["combination"]["sources"]] == [2, 1]
    assert job.ws.datasets() == []
    dataset = save(job.ws, defaults(result))
    assert not dataset["confirmed"]
    assert query_table(job, dataset, Plan(metric="sum", field="金额"))[0]["total"] == [Decimal(55)]
    reused = combine(job, spec)
    assert reused["reused"] and reused["id"] == result["id"]
    assert save(job.ws, defaults(reused))["reused"]


def test_append_does_not_skip_incompatible_or_duplicate_tables(job, monkeypatch):
    first = csv(job, "一月", "ID,金额\n001,20")
    other = csv(job, "二月", "金额,编号\n10,2")
    with pytest.raises(UserError, match="二月.csv.*缺少 ID.*多出 编号"):
        combine(job, Combination(mode="append", tables=[first, other]))
    with pytest.raises(UserError, match="重复选择"):
        combine(job, Combination(mode="append", tables=[first, first]))
    second = csv(job, "三月", "ID,金额\n002,10")
    monkeypatch.setattr("studio.combine.MAX_ROWS", 1)
    with pytest.raises(UserError, match="超过 5000 万行"):
        combine(job, Combination(mode="append", tables=[first, second]))
    assert len(list(job.ws.tables.glob("*.duckdb"))) == 3


def test_multi_join_uses_original_main_for_each_match_rate(job):
    main = csv(job, "订单", "sku,地区,金额\n01,东,10\n01,西,20\n01,东,30\n02,东,40\n03,北,50")
    goods = csv(
        job, "商品", "商品号,区域,品类,金额,手机\n01,东,水果,5,111\n01,西,水产,6,222\n2,东,粮油,8,333"
    )
    areas = csv(job, "区域", "地区,分部\n东,A\n北,B")
    spec = Combination(
        mode="join",
        tables=[main, goods, areas],
        joins=[
            dict(kind="left", keys=[("sku", "商品号"), ("地区", "区域")]),
            dict(kind="inner", keys=[("地区", "地区")]),
        ],
    )
    profile = combine(job, spec)
    assert profile["rows"] == 4
    stats = profile["combination"]["joins"]
    assert [s["matched"] for s in stats] == [3, 4]
    assert stats[0]["renamed"] == {"金额": "附表1_金额"}
    assert sorted(profile["preview"]) == [
        ["01", "东", "10", "水果", "5", "••••", "A"],
        ["01", "东", "30", "水果", "5", "••••", "A"],
        ["02", "东", "40", None, None, None, "A"],
        ["03", "北", "50", None, None, None, "B"],
    ]
    ds = save(job.ws, defaults(profile))
    assert query_table(job, ds, Plan(metric="sum", field="金额"))[0]["total"] == [Decimal("130")]
    assert job.ws.profile(main)["rows"] == 5
    spec.joins[0].kind = "inner"
    filtered = combine(job, spec)
    assert filtered["id"] != profile["id"] and filtered["rows"] == 2
    assert [s["matched"] for s in filtered["combination"]["joins"]] == [3, 4]


@pytest.mark.parametrize(
    "rows, right, error",
    [
        ("1,x\n1,y", "编号", "1 组重复值"),
        (",x\n2,y", "编号", "1 组空值"),
        (" ,x", "编号", "1 组空值"),
        ("2,x", "编号", "没有匹配行"),
        ("1,x", "手机", "受限列"),
        ("1,x", "不存在", "不存在"),
    ],
)
def test_join_guards(job, rows, right, error):
    main = csv(job, "主表", "编号,数值\n1,2")
    other = csv(job, "附表", "编号,手机\n" + rows)
    spec = Combination(mode="join", tables=[main, other], joins=[dict(kind="inner", keys=[("编号", right)])])
    with pytest.raises(UserError, match=error):
        combine(job, spec)
    assert len(list(job.ws.tables.glob("*.duckdb"))) == 2
    assert not job.ws.datasets()


def test_only_declared_keys_and_join_types(job):
    main = csv(job, "主表", '"A""B",金额\n01,2')
    other = csv(job, "附表", "sku,名称\n01,橙子")
    pair = [main, other]
    with pytest.raises(ValidationError):
        Combination(mode="join", tables=pair, joins=[dict(kind="cross", keys=[("A", "sku")])])
    with pytest.raises(UserError, match="设置关联条件"):
        combine(job, Combination(mode="join", tables=pair))
    link = dict(kind="left", keys=[('A"B', "sku")])
    result = combine(job, Combination(mode="join", tables=pair, joins=[link]))
    assert result["preview"] == [["01", "2", "橙子"]]
    with pytest.raises(UserError, match="重复使用"):
        combine(job, Combination(mode="join", tables=pair, joins=[dict(kind="left", keys=link["keys"] * 2)]))


def test_restricted_field_stays_masked_after_switching_mode(job):
    a = csv(job, "甲", "编号,预算\n001,40")
    b = csv(job, "乙", "编号,预算\n001,15")
    restricted = {b: ["预算"]}
    combined = combine(job, Combination(mode="append", tables=[a, b], restricted=restricted))
    assert combined["preview"] == [["001", "••••"], ["001", "••••"]]
    assert "min" not in combined["fields"][1]
    definition = defaults(combined)
    definition.fields["预算"].role = "number"
    with pytest.raises(UserError, match="受限"):
        save(job.ws, definition)
    spec = Combination(
        mode="join", tables=[a, b], restricted=restricted, joins=[dict(kind="left", keys=[("编号", "编号")])]
    )
    joined = combine(job, spec)
    assert joined["preview"] == [["001", "40", "••••"]]
    spec.joins[0].keys = [("预算", "预算")]
    with pytest.raises(UserError, match="受限"):
        combine(job, spec)
