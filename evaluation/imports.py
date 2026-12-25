"""Measure the two official files. Run each measurement in a fresh process and workspace."""

import json
import platform
import subprocess
import sys
import tempfile
import time

import psutil

from studio.ingest import sample_source, scan
from studio.storage import ROOT, Workspace, now
from studio.tasks import Job

EXPECTED = {"retail": [525461, 541910], "taxi": [2964624]}


def measure(dataset):
    tmp = ROOT / ".runtime"
    tmp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="import-") as home:
        store = Workspace(home)
        start = time.perf_counter()
        job = Job(store, store.start("scan"), "scan")
        job.progress("读取并验证文件")
        accepted = time.perf_counter()
        source = sample_source(store, dataset)
        tables = []
        for name in source["sheets"] or [""]:
            since = time.perf_counter()
            p = scan(job, source, name)
            tables.append(
                {
                    "sheet": name,
                    "rows": p["rows"],
                    "columns": len(p["fields"]),
                    "seconds": round(time.perf_counter() - since, 3),
                    "preview": len(p["preview"]),
                }
            )
        job.finish("done", "完成")
        duration = time.perf_counter() - start
        memory = psutil.Process().memory_info()
        first = round(1000 * (accepted - start), 2)
        correct = [t["rows"] for t in tables] == EXPECTED[dataset] and all(t["preview"] == 50 for t in tables)
        return dict(
            dataset=dataset,
            file=source["name"],
            sha256=source["file"].split(".")[0],
            size=source["size"],
            tables=tables,
            seconds=round(duration, 3),
            first_status_ms=first,
            peak_working_set_mib=round(memory.peak_wset / 2**20, 1) if hasattr(memory, "peak_wset") else None,
            passed=correct and duration <= 120 and first < 1000,
        )


def main():
    if len(sys.argv) > 1:
        print(json.dumps(measure(sys.argv[1])))
        return
    records = []
    folder = ROOT / "test-results"
    folder.mkdir(exist_ok=True)
    result = dict(
        started=now(),
        system=platform.system() + " " + platform.release(),
        python=platform.python_version(),
        logical_cores=psutil.cpu_count(),
        physical_cores=psutil.cpu_count(logical=False),
        memory_gib=round(psutil.virtual_memory().total / 2**30, 1),
        runs=records,
        scope="每次独立进程和新工作区，系统文件缓存未清除。含文件校验、落盘、全表读取与画像，不含启动、浏览器上传及人工确认。",
    )
    for trial in (1, 2, 3):
        for name in EXPECTED:
            raw = subprocess.check_output([sys.executable, "-m", "evaluation.imports", name], cwd=ROOT)
            row = json.loads(raw)
            records.append(dict(trial=trial, **row))
            print(
                trial,
                name,
                row["seconds"],
                "s",
                row["peak_working_set_mib"],
                "MiB",
                row["passed"],
                flush=True,
            )
            (folder / "imports.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
            )
    if not all(r["passed"] for r in records):
        sys.exit("至少有一次未达到导入标准。")


if __name__ == "__main__":
    main()
