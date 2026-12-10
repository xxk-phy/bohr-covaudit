#!/usr/bin/env python3
"""ARM 入口：在给定案例上跑一遍覆盖率审计，产物落 /app/output。永不崩，失败也留 run.log。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLI = os.path.join(ROOT, "scripts", "cov_cli.py")

WORK = os.environ.get("COVAUDIT_WORK", "/app/work")
OUT = os.environ.get("COVAUDIT_OUT", "/app/output")
CASES = ["/input/case.json", os.path.join(ROOT, "examples", "case_cov.json")]


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line)
    os.makedirs(WORK, exist_ok=True)
    with open(os.path.join(WORK, "run.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def main():
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    case = next((p for p in CASES if os.path.exists(p)), None)
    if not case:
        log("no case.json found")
        json.dump({"case_id": None, "status": "failed",
                   "reason": "未找到 /input/case.json，本 Skill 无法在没有参考集的情况下计算覆盖率"},
                  open(os.path.join(OUT, "result.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        return 2
    demo = case.endswith("case_cov.json")
    log(f"case = {case}" + ("（随包示例，非正式案例）" if demo else ""))

    cmd = [sys.executable, CLI, "all", "--case", case, "--work", WORK, "--out", OUT]
    log("run: " + " ".join(cmd))
    t0 = time.monotonic()
    r = subprocess.run(cmd, capture_output=True, text=True)
    elapsed = time.monotonic() - t0
    log(f"exit={r.returncode} wall={elapsed:.2f}s")
    if r.stdout:
        log("stdout_tail:\n" + r.stdout[-3000:])
    if r.stderr:
        log("stderr_tail:\n" + r.stderr[-2000:])

    rp = os.path.join(OUT, "result.json")
    if os.path.exists(rp):
        try:
            d = json.load(open(rp, encoding="utf-8"))
            out_bytes = sum(os.path.getsize(os.path.join(OUT, f))
                            for f in os.listdir(OUT) if os.path.isfile(os.path.join(OUT, f)))
            d["execution_budget"] = {
                "model_requests": 0, "wall_seconds": round(elapsed, 3),
                "output_bytes": out_bytes, "python": sys.version.split()[0],
                "note": "判定、归因、统计全为确定性代码；同一输入重复运行一致",
            }
            if demo:
                d["is_demo_run"] = True
                d["demo_note"] = ("本次运行使用随包示例 examples/case_cov.json，仅验证流程，"
                                  "不是赛事正式案例的输出")
            json.dump(d, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            log(f"result.json ok: coverage={d.get('coverage', {}).get('coverage')} "
                f"status={d.get('status')}")
        except Exception as e:  # noqa: BLE001
            log(f"post-process failed: {e}")
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())