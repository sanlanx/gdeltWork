"""实体归一：把 entities.jsonl 里的岛礁、群岛对到 geo/ 名录的标准 ID 和轮廓。

LLM 抽出来的名字五花八门（仁愛礁、仁愛暗沙、Ayungin Shoal、사비나 암초……），name_zh 还会译错
（파라셀 군도 → 中业群岛）。这里按名录别名查，原文 name 优先，对不上再查 name_zh。

用法（先跑 extract_entities.py 和 geo/build_islands.py）：
  python normalize.py
  python normalize.py --start 2026-10-24 --end 2026-10-24
输出到 data/<YYYYMMDD>/：
  mentions.jsonl   一行一次提及，带标准 ID、轮廓编号，字段见 README.md
  unmatched.jsonl  对不上名录的 maritime_feature，补别名用（location 对不上是常态，不列）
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
TYPES = ("maritime_feature", "location")  # location 里偶尔也有岛礁，一起查
_t2s = opencc.OpenCC("t2s")


def key(s: str) -> str:
    """匹配用：全半角统一、繁转简、小写、去掉空格和标点。越南文声调符号保留。"""
    s = unicodedata.normalize("NFKC", s or "")
    s = _t2s.convert(s).casefold()
    return re.sub(r"[\W_]+", "", s)


def load_index() -> dict[str, dict]:
    """别名 key → 名录条目。岛礁从 islands.geojson 读（带轮廓编号），群岛从 gazetteer.yaml 读。"""
    islands = GEO / "islands.geojson"
    if not islands.exists():
        raise SystemExit("没有 geo/islands.geojson，先运行 python geo/build_islands.py")
    gaz = yaml.safe_load((GEO / "gazetteer.yaml").open(encoding="utf-8"))
    entries = [{"id": g["id"], "level": "group", "name_zh": g["name_zh"], "group": g["id"],
                "aliases": g.get("aliases", []), "coastline_index": None, "point": None} for g in gaz["groups"]]
    for f in json.loads(islands.read_text(encoding="utf-8"))["features"]:
        p = f["properties"]
        entries.append({"id": p["id"], "level": "feature", "name_zh": p["name_zh"], "group": p["group"],
                        "aliases": p["aliases"], "coastline_index": p["coastline_index"], "point": p["point"]})
    index, clash = {}, []
    for e in entries:
        for name in (e["name_zh"], *e["aliases"]):
            k = key(name)
            if k in index and index[k]["id"] != e["id"]:
                clash.append(f"{name}：{index[k]['id']} / {e['id']}")
            index[k] = e
    if clash:
        raise SystemExit("名录里有别名重复，改 gazetteer.yaml：\n  " + "\n  ".join(clash))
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
            if ent["type"] not in TYPES:
                continue
            hit, by, other = match(ent, index)
            if not hit:
                if ent["type"] == "maritime_feature":
                    unmatched.append({"gkg_id": r["gkg_id"], "name": ent.get("name"), "name_zh": ent.get("name_zh"),
                                      "mention": ent.get("mention")})
                continue
            if other:
                conflicts.append(f"{ent.get('name')}→{hit['name_zh']}，name_zh「{ent.get('name_zh')}」→{other['name_zh']}")
            mentions.append({
                "date": dates.get(r["gkg_id"]), "gkg_id": r["gkg_id"], "url": r["url"], "title": r["title"],
                "relevance": r["relevance"], "scs_topic": r["scs_topic"],
                "id": hit["id"], "level": hit["level"], "name_zh": hit["name_zh"], "group": hit["group"],
                "coastline_index": hit["coastline_index"], "point": hit["point"],
                "raw_name": ent.get("name"), "raw_name_zh": ent.get("name_zh"), "raw_type": ent["type"],
                "matched_by": by, "countries": ent.get("countries", []), "mention": ent.get("mention"),
                "role": ent.get("role"),
            })

    for name, rows in (("mentions.jsonl", mentions), ("unmatched.jsonl", unmatched)):
        with (d / name).open("w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in rows)

    ids = Counter(m["name_zh"] for m in mentions)
    print(f"{day}：对上 {len(mentions)} 次（{len(ids)} 个岛礁/群岛，{len({m['gkg_id'] for m in mentions})} 篇），"
          f"未对上 maritime_feature {len(unmatched)} 个")
    print("  " + "、".join(f"{k}×{n}" for k, n in ids.most_common()))
    for c in conflicts:
        print(f"  name 和 name_zh 不一致，按 name：{c}")
    for u in unmatched:
        print(f"  未对上：{u['name']}（{u['name_zh']}）")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default=START_DATE)
    ap.add_argument("--end", default=END_DATE)
    args = ap.parse_args()
    index = load_index()
    start, end = parse_date(args.start), parse_date(args.end)
    for i in range((end - start).days + 1):
        run(f"{start + timedelta(days=i):%Y%m%d}", index)


if __name__ == "__main__":
    main()
