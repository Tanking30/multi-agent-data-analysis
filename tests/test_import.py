from pathlib import Path
import pytest

from studio.ingest import stage, scan, sample_source
from studio.storage import UserError


def csv_file(ws, text):
    path = ws.home / "input.csv"
    path.write_text(text, encoding="utf-8-sig")
    return stage(ws, path)


def test_T01_csv(job):
    item = csv_file(job.ws, "代码,金额,日期,会员号\n001,,2026-01-01,A\n002,0,2026-01-02,B\n")
    result = scan(job, item)
    assert result["preview"][0][0] == "001"
    assert result["preview"][0][1] is None
    assert result["preview"][1][1] == "0"
    fields = result["fields"]
    assert fields[0]["role"] == "id"
    assert fields[1]["empty"] == 1
    assert fields[2]["min"] == "2026-01-01"
    assert fields[2]["role"] == "time"
    assert scan(job, item)["id"] == result["id"]


@pytest.mark.parametrize("text", ["a,a\n1,2", "a,A\n1,2", "a,\n1,2", "", "a,b\n", "a,b\n1,2,3\n"])
def test_T01_bad_files(job, text):
    with pytest.raises(UserError):
        scan(job, csv_file(job.ws, text))


def test_invalid_file_handles(job):
    with pytest.raises(UserError):
        scan(job, {"file": "../anything.csv", "name": "x.csv"})
    with pytest.raises(UserError):
        stage(job.ws, Path("README.md"))


def test_T02_workbook_sheets(job):
    item = sample_source(job.ws, "retail")
    assert item["sheets"] == ["Year 2009-2010", "Year 2010-2011"]
    with pytest.raises(UserError):
        scan(job, item)
    assert scan(job, item, item["sheets"][0])["rows"] == 525461
    assert scan(job, item, item["sheets"][1])["rows"] == 541910


def test_T05_parquet(job):
    item = sample_source(job.ws, "taxi")
    profile = scan(job, item)
    assert profile["rows"] == 2964624
    assert len(profile["preview"]) == 50
    assert profile["fields"][1]["role"] == "time"
