"""从下载到入库一条龙：按天依次跑 gdelt_scs → fetch_text → extract_entities → normalize →
normalize_vessels → extract_vessel_persons → import_to_db，一天跑完再跑下一天。改下面的 START_DATE、END_DATE 后运行：
  export MYSQL_PWD=xxx      # 不设则开头提示输入一次
  nohup python pipeline.py > pipeline.log 2>&1 &

重跑、日期重叠都是安全的，已做过的步骤会跳过：
  - gdelt_scs：summary.json 已存在且没有缺批就跳过；有缺批时重跑（raw 还在的话只补下缺的批）
  - fetch_text：texts.jsonl 已存在且 gdelt_scs 这次没重跑就跳过
  - extract_entities：自己会跳过已抽过的文章，只抽新的和上次失败的
  - normalize、normalize_vessels、extract_vessel_persons：每次重算，几秒钟
  - import_to_db：按 gkg_id 先删后插，重复导入不会重复
raw/<日期>/ 只有 gdelt_scs 和 fetch_text 用到。这两步完成且没有缺批，就删掉这一天的 raw。
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

# nohup ~/.local/ollama/bin/ollama serve > ~/ollama.log 2>&1 &  启动
# ===== 要改的只有这里 =====
START_DATE = "2026-10-30"   # 闭区间，两头都包含
END_DATE = "2026-11-06"
PROXY = "http://127.0.0.1:7897"   # 抓正文用的代理，不用代理写 None
DELETE_RAW = False           # 一天处理完删掉 raw/<日期>/（每天约 800 MB）
# ==========================

HERE = Path(__file__).resolve().parent
PY = sys.executable
OLLAMA_TAGS = "http://127.0.0.1:11434/api/tags"


def step(script: str, ymd: str, *extra: str, env: dict | None = None) -> None:
    """跑一步，失败就整体停下（多半是 Ollama、数据库、网络这类每天都会遇到的问题）。"""
    cmd = [PY, str(HERE / script), "--start", ymd, "--end", ymd, *extra]
    print(f"\n[{datetime.now():%H:%M:%S}] {ymd} {script}", flush=True)
    if subprocess.run(cmd, cwd=HERE, env=env).returncode != 0:
        raise SystemExit(f"{ymd} {script} 失败，已停止。修好后直接重跑 pipeline.py，做完的步骤会跳过")


def missing_slices(day_dir: Path) -> list[str] | None:
    """summary.json 里的缺批；没有 summary.json（gdelt_scs 没跑完）返回 None。"""
    f = day_dir / "summary.json"
    return json.loads(f.read_text(encoding="utf-8"))["missing_slices"] if f.exists() else None


def run_day(ymd: str, db_env: dict) -> None:
    day_dir, raw_dir = HERE / "data" / ymd, HERE / "raw" / ymd
    fetched = False
    if missing_slices(day_dir) == []:
        print(f"\n{ymd} gdelt_scs 已完成，跳过")
    else:
        step("gdelt_scs.py", ymd)
        fetched = True
    if (day_dir / "texts.jsonl").exists() and not fetched:
        print(f"{ymd} fetch_text 已完成，跳过")
    else:
        step("fetch_text.py", ymd, *(["--proxy", PROXY] if PROXY else []))
    step("extract_entities.py", ymd)
    step("normalize.py", ymd)
    step("normalize_vessels.py", ymd)
    step("extract_vessel_persons.py", ymd)
    step("import_to_db.py", ymd, env=db_env)

    miss = missing_slices(day_dir)
    if not DELETE_RAW or not raw_dir.exists():
        return
    if miss:
        # GDELT 偶尔漏发，过几天可能补上；留着 raw，重跑时只下缺的批
        print(f"{ymd} 有 {len(miss)} 个缺批，保留 {raw_dir}，过几天重跑本脚本会补")
    else:
        shutil.rmtree(raw_dir)
        print(f"{ymd} 已删除 {raw_dir}")


def main() -> None:
    from gdelt_scs import parse_date
    start, end = parse_date(START_DATE), parse_date(END_DATE)
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if start > end:
        raise SystemExit(f"START_DATE {START_DATE} 晚于 END_DATE {END_DATE}")
    if end >= today:
        raise SystemExit(f"END_DATE 要早于今天（UTC {today:%Y-%m-%d}），当天的 GDELT 还没发完")
    try:
        requests.get(OLLAMA_TAGS, timeout=5).raise_for_status()
    except requests.RequestException:
        raise SystemExit("Ollama 没启动，先运行：~/.local/ollama/bin/ollama serve &")
    db_env = dict(os.environ)
    if not db_env.get("MYSQL_PWD"):
        if not sys.stdin.isatty():
            raise SystemExit("后台运行要先 export MYSQL_PWD=xxx，没法交互输入密码")
        db_env["MYSQL_PWD"] = getpass.getpass("MySQL 密码：")  # 只问一次，传给每天的 import_to_db

    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    print(f"{START_DATE} 至 {END_DATE}，共 {len(days)} 天")
    for d in days:
        run_day(f"{d:%Y%m%d}", db_env)
    print("\n全部完成")


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    main()
