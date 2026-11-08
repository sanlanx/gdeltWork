"""舰船归一：把 entities.jsonl 里的 vessel 对到 geo/vessels.yaml 名录的标准 ID。

类似 normalize.py，原文 name 优先，对不上再查 name_zh。
对不上的输出到 unmatched_vessels.jsonl，用于补充名录。

用法（先跑 extract_entities.py）：
  python normalize_vessels.py
  python normalize_vessels.py --start 2026-10-24 --end 2026-10-24
输出到 data/<YYYYMMDD>/：
  vessel_mentions.jsonl   一行一次提及，带标准 ID、MMSI
  unmatched_vessels.jsonl 对不上的 vessel，用于补名录
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import timedelta
from pathlib import Path

import opencc
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gdelt_scs import END_DATE, START_DATE, parse_date  # noqa: E402

GEO = HERE / "geo"
_t2s = opencc.OpenCC("t2s")


def key(s: str) -> str:
    """匹配用：全半角统一、繁转简、小写、去掉空格和标点。"""
    s = unicodedata.normalize("NFKC", s or "")
    s = _t2s.convert(s).casefold()
    return re.sub(r"[\W_]+", "", s)


def load_vessel_index() -> dict[str, dict]:
    """别名 key → 名录条目。"""
    vessels_file = GEO / "vessels.yaml"
    if not vessels_file.exists():
        raise SystemExit("没有 geo/vessels.yaml，先创建舰船名录")
    data = yaml.safe_load(vessels_file.open(encoding="utf-8"))
    vessels = data.get("vessels", [])

    index, clash = {}, []
    for v in vessels:
        entry = {
            "id": v["id"],
            "name_zh": v["name_zh"],
            "vessel_type": v["vessel_type"],
            "country": v["country"],
            "mmsi": v.get("mmsi"),
            "hull_number": v.get("hull_number"),
            "aliases": v.get("aliases", []),
        }
        for name in (v["name_zh"], *v.get("aliases", [])):
            k = key(name)
            if k in index and index[k]["id"] != entry["id"]:
                clash.append(f"{name}：{index[k]['id']} / {entry['id']}")
            index[k] = entry

    if clash:
        raise SystemExit("名录里有别名重复，改 vessels.yaml：\n  " + "\n  ".join(clash))
    return index


def match(ent: dict, index: dict) -> tuple[dict | None, str | None, dict | None]:
    """返回（名录条目, 用哪个字段对上的, name 和 name_zh 对到不同条目时 name_zh 那条）。"""
    by_name = index.get(key(ent.get("name")))
    by_zh = index.get(key(ent.get("name_zh")))
    if by_name:
        return by_name, "name", by_zh if by_zh and by_zh["id"] != by_name["id"] else None
    if by_zh:
        return by_zh, "name_zh", None
    return None, None, None


def run(day: str, index: dict) -> None:
    d = HERE / "data" / day
    src = d / "entities.jsonl"
    if not src.exists():
        print(f"{day}：没有 entities.jsonl，跳过")
        return

    dates = {}
    if (d / "articles.jsonl").exists():
        for line in (d / "articles.jsonl").open(encoding="utf-8"):
            a = json.loads(line)
            dates[a["gkg_id"]] = a.get("date")

    mentions, unmatched, conflicts = [], [], []
    for line in src.open(encoding="utf-8"):
        r = json.loads(line)
        for ent in r.get("entities", []):
            if ent["type"] != "vessel":
                continue

            hit, by, other = match(ent, index)

            if not hit:
                # 未匹配的也入库，vessel_id 为 None
                unmatched.append({
                    "gkg_id": r["gkg_id"],
                    "name": ent.get("name"),
                    "name_zh": ent.get("name_zh"),
                    "countries": ent.get("countries", []),
                    "mention": ent.get("mention"),
                })
                mentions.append({
                    "date": dates.get(r["gkg_id"]),
                    "gkg_id": r["gkg_id"],
                    "url": r["url"],
                    "title": r["title"],
                    "relevance": r["relevance"],
                    "scs_topic": r["scs_topic"],
                    "vessel_id": None,
                    "name_zh": None,
                    "vessel_type": None,
                    "country": None,
                    "mmsi": None,
                    "hull_number": None,
                    "raw_name": ent.get("name"),
                    "raw_name_zh": ent.get("name_zh"),
                    "matched_by": "unmatched",
                    "countries": ent.get("countries", []),
                    "mention": ent.get("mention"),
                    "role": ent.get("role"),
                })
                continue

            if other:
                conflicts.append(
                    f"{ent.get('name')}→{hit['name_zh']}，"
                    f"name_zh「{ent.get('name_zh')}」→{other['name_zh']}"
                )

            mentions.append({
                "date": dates.get(r["gkg_id"]),
                "gkg_id": r["gkg_id"],
                "url": r["url"],
                "title": r["title"],
                "relevance": r["relevance"],
                "scs_topic": r["scs_topic"],
                "vessel_id": hit["id"],
                "name_zh": hit["name_zh"],
                "vessel_type": hit["vessel_type"],
                "country": hit["country"],
                "mmsi": hit["mmsi"],
                "hull_number": hit["hull_number"],
                "raw_name": ent.get("name"),
                "raw_name_zh": ent.get("name_zh"),
                "matched_by": by,
                "countries": ent.get("countries", []),
                "mention": ent.get("mention"),
                "role": ent.get("role"),
            })

    for name, rows in (("vessel_mentions.jsonl", mentions), ("unmatched_vessels.jsonl", unmatched)):
        with (d / name).open("w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in rows)

    matched = [m for m in mentions if m["vessel_id"] is not None]
    ids = Counter(m["name_zh"] for m in matched)
    print(
        f"{day}：舰船提及 {len(mentions)} 次（对上 {len(matched)} 次 {len(ids)} 艘舰船，"
        f"未对上 {len(unmatched)} 个），涉及 {len({m['gkg_id'] for m in mentions})} 篇"
    )
    if ids:
        print("  对上：" + "、".join(f"{k}×{n}" for k, n in ids.most_common(10)))
    for c in conflicts:
        print(f"  name 和 name_zh 不一致，按 name：{c}")
    for u in unmatched[:20]:  # 只打印前20个，避免刷屏
        print(f"  未对上：{u['name']}（{u['name_zh']}）")
    if len(unmatched) > 20:
        print(f"  ... 还有 {len(unmatched) - 20} 个未对上")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default=START_DATE)
    ap.add_argument("--end", default=END_DATE)
    args = ap.parse_args()
    index = load_vessel_index()
    start, end = parse_date(args.start), parse_date(args.end)
    for i in range((end - start).days + 1):
        run(f"{start + timedelta(days=i):%Y%m%d}", index)


if __name__ == "__main__":
    main()
