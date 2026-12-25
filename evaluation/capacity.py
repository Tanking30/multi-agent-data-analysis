"""Exercise the upload and row limits over loopback without loading the CSV in memory."""

import json
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import duckdb
import httpx
import uvicorn

from studio.api import create_app
from studio.ingest import MAX_BYTES, MAX_ROWS
from studio.provider import Config, Provider
from studio.storage import ROOT


def body():
    header = b"qty,kind\n"
    yield header
    longer = MAX_BYTES - len(header) - MAX_ROWS * 20
    for size, n in [(21, longer), (20, MAX_ROWS - longer)]:
        line = b"1," + b"a" * (size - 3) + b"\n"
        block = line * 32768
        for _ in range(n // 32768):
            yield block
        yield line * (n % 32768)


@contextmanager
def isolated(path):
    app = create_app(path, Provider(Config()))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.05)
            url = f"http://127.0.0.1:{sock.getsockname()[1]}/api/"
            with httpx.Client(
                base_url=url, headers={"x-workbench": "1"}, trust_env=False, timeout=120
            ) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(30)
            assert not thread.is_alive()


def submit(client, route, payload):
    ident = client.post(route, json=payload).raise_for_status().json()["id"]
    deadline = time.monotonic() + 320
    while time.monotonic() < deadline:
        job = client.get("runs/" + ident).raise_for_status().json()
        if job["status"] not in ("queued", "running", "reviewing"):
            return job
        time.sleep(0.25)
    raise TimeoutError("任务未结束")


def scan(client, upload):
    return submit(client, "scan", {k: upload[k] for k in ("file", "name")})


def analyze(client, preview, question):
    ds = client.post("datasets", json=preview["definition"]).raise_for_status().json()
    start = time.monotonic()
    run = submit(client, "ask", {"question": question, "dataset": ds["id"], "mode": "offline"})
    assert run["status"] == "done", run["progress"]
    assert not run["result"]["usage"]["calls"]
    return run["result"], round(time.monotonic() - start, 2)


def main():
    folder = ROOT / ".runtime" / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp, isolated(Path(tmp)) as client:
        start = time.monotonic()
        upload = (
            client.post("files?name=capacity.csv", content=body(), headers={"content-length": str(MAX_BYTES)})
            .raise_for_status()
            .json()
        )
        assert upload["size"] == 1_048_576_000
        saved = time.monotonic()
        result = scan(client, upload)
        assert result["status"] == "done", result["progress"]
        rows = result["result"]["profile"]["rows"]
        assert rows == 50_000_000
        duration = time.monotonic() - saved
        sums, query_s = analyze(client, result["result"], "qty 合计")
        assert float(sums["kpis"][0]["value"]) == rows
        one = client.post("files?name=one.csv", content=b"qty,kind\n1,a\n").raise_for_status().json()
        single = scan(client, one)["result"]
        overflow = submit(
            client,
            "combine",
            {"mode": "append", "tables": [result["result"]["profile"]["id"], single["profile"]["id"]]},
        )
        assert overflow["status"] == "failed" and "5000 万行" in overflow["progress"]
        valid = Path(tmp) / "valid.parquet"
        parquet = Path(tmp) / "oversize.parquet"
        with duckdb.connect(config={"threads": 2, "memory_limit": "256MB"}) as db:
            db.execute(
                "COPY (SELECT (i%2)::INT AS group_id, 10 AS impressions, (1+i%2)::INT AS clicks FROM range(50000000) t(i)) TO ? (FORMAT PARQUET)",
                [str(valid)],
            )
            db.execute("COPY (SELECT 1 AS x FROM range(50000001)) TO ? (FORMAT PARQUET)", [str(parquet)])
        start_parquet = time.monotonic()
        with valid.open("rb") as src:
            accepted = client.post("files?name=valid.parquet", content=src).raise_for_status().json()
        regular = scan(client, accepted)
        assert regular["status"] == "done" and regular["result"]["profile"]["rows"] == rows
        parquet_s = time.monotonic() - start_parquet
        dim = (
            client.post("files?name=channel.csv", content=b"group_id,channel\n0,A\n1,B\n")
            .raise_for_status()
            .json()
        )
        lookup = scan(client, dim)["result"]["profile"]
        start_join = time.monotonic()
        joined = submit(
            client,
            "combine",
            {
                "mode": "join",
                "tables": [regular["result"]["profile"]["id"], lookup["id"]],
                "joins": [{"kind": "left", "keys": [["group_id", "group_id"]]}],
            },
        )
        assert joined["status"] == "done", joined["progress"]
        assert joined["result"]["profile"]["rows"] == rows
        join_s = time.monotonic() - start_join
        ads, ctr_s = analyze(client, joined["result"], "按渠道看CTR")
        ctr = float(ads["kpis"][0]["value"])
        assert ctr == 15
        groups = {r[0]: float(r[1]) for r in ads["tables"][0]["rows"]}
        assert groups == {"A": 10, "B": 20}
        with parquet.open("rb") as src:
            large = client.post("files?name=oversize.parquet", content=src).raise_for_status().json()
        blocked = scan(client, large)
        assert blocked["status"] == "failed" and "5000 万行" in blocked["progress"]
        assert len(client.get("datasets").json()) == 2
        report = dict(
            csv_bytes=upload["size"],
            csv_rows=rows,
            upload_s=round(saved - start, 2),
            scan_s=round(duration, 2),
            csv_sum=rows,
            csv_sum_s=query_s,
            append_rejection=overflow["progress"],
            parquet_rows=rows,
            parquet_upload_scan_s=round(parquet_s, 2),
            joined_rows=rows,
            join_s=round(join_s, 2),
            overall_ctr_pct=ctr,
            channel_ctr_pct=groups,
            ctr_s=ctr_s,
            rejected_parquet_rows=50_000_001,
            rejection=blocked["progress"],
        )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    (ROOT / "test-results").mkdir(exist_ok=True)
    (ROOT / "test-results" / "capacity.json").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
