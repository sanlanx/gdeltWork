"""导入 JSONL 数据到 MySQL（先执行 schema.sql 建库建表）。

数据来源：
  articles.jsonl         文章元数据（GDELT）
  entities.jsonl         LLM 结果：relevance、scs_topic、summary、model 和实体
  mentions.jsonl         岛礁归一结果（normalize.py）
  vessel_mentions.jsonl  舰船归一结果（normalize_vessels.py）
  geo/vessels.yaml       舰船名录，先导入，vessel_mentions 外键依赖它

没有抽取结果的文章（没抓到正文）不导入，因为 relevance 是 NOT NULL。
同一天重复导入是安全的：按该天文件里的 gkg_id 先删后插。

依赖：pip install pymysql
用法：
  export MYSQL_PWD=xxx   # 不设则运行时提示输入，避免密码出现在命令行历史里
  python import_to_db.py --start 2026-10-24 --end 2026-10-24
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pymysql
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gdelt_scs import END_DATE, START_DATE, parse_date  # noqa: E402

OTHER_TYPES = {"person", "location", "military_unit", "equipment", "government", "document", "operation"}


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]


def to_dt(s: str | None) -> str | None:
    """'2026-10-24T02:30:00Z' → '2026-10-24 02:30:00'（UTC）。MySQL DATETIME 不认末尾的 Z。"""
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M:%S")


def js(v) -> str:
    return json.dumps(v if v is not None else [], ensure_ascii=False)


def import_vessels(cur) -> int:
    """geo/vessels.yaml → vessels 表（按 id 覆盖更新）。"""
    path = HERE / "geo" / "vessels.yaml"
    if not path.exists():
        return 0
    vessels = yaml.safe_load(path.open(encoding="utf-8")).get("vessels", [])
    for v in vessels:
        cur.execute(
            """INSERT INTO vessels (id, name_zh, vessel_type, country, mmsi, hull_number, aliases, notes)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE name_zh=VALUES(name_zh), vessel_type=VALUES(vessel_type),
                 country=VALUES(country), mmsi=VALUES(mmsi), hull_number=VALUES(hull_number),
                 aliases=VALUES(aliases), notes=VALUES(notes)""",
            (v["id"], v["name_zh"], v["vessel_type"], v["country"],
             str(v["mmsi"]) if v.get("mmsi") else None,
             str(v["hull_number"]) if v.get("hull_number") else None,
             js(v.get("aliases")), v.get("notes")),
        )
    return len(vessels)


def import_day(cur, day: str) -> None:
    d = HERE / "data" / day
    articles = {a["gkg_id"]: a for a in read_jsonl(d / "articles.jsonl")}
    results = read_jsonl(d / "entities.jsonl")
    if not results:
        print(f"{day}：没有 entities.jsonl，跳过")
        return

    ids = [r["gkg_id"] for r in results if r["gkg_id"] in articles]
    missing = len(results) - len(ids)

    # 先删后插。子表有 ON DELETE CASCADE，但 articles 用 upsert 不会触发，所以子表显式删
    marks = ",".join(["%s"] * len(ids))
    for table in ("entities", "island_mentions", "vessel_mentions", "vessel_person_relations", "other_mentions"):
        cur.execute(f"DELETE FROM {table} WHERE gkg_id IN ({marks})", ids)

    n = {"articles": 0, "entities": 0, "other_mentions": 0}
    for r in results:
        a = articles.get(r["gkg_id"])
        if not a:
            continue
        date = to_dt(a.get("date"))
        cur.execute(
            """INSERT INTO articles
               (gkg_id, date, url, title, source, source_lang, countries, relevance, scs_topic,
                summary, model, word_count, tone)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE date=VALUES(date), url=VALUES(url), title=VALUES(title),
                 source=VALUES(source), source_lang=VALUES(source_lang), countries=VALUES(countries),
                 relevance=VALUES(relevance), scs_topic=VALUES(scs_topic), summary=VALUES(summary),
                 model=VALUES(model), word_count=VALUES(word_count), tone=VALUES(tone)""",
            (a["gkg_id"], date, a["url"], a["title"], a.get("source"), a.get("source_lang"),
             js(a.get("countries")), r["relevance"], r.get("scs_topic"), r.get("summary"),
             r.get("model"), a.get("word_count"), a.get("tone")),
        )
        n["articles"] += 1
        for ent in r.get("entities", []):
            row = (ent.get("name"), ent.get("name_zh"), js(ent.get("countries")),
                   ent.get("mention"), ent.get("role"))
            cur.execute(
                """INSERT INTO entities (gkg_id, entity_type, name, name_zh, countries, mention, role)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (r["gkg_id"], ent["type"], *row),
            )
            n["entities"] += 1
            if ent["type"] in OTHER_TYPES:
                cur.execute(
                    """INSERT INTO other_mentions (gkg_id, date, entity_type, name, name_zh, countries, mention, role)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (r["gkg_id"], date, ent["type"], *row),
                )
                n["other_mentions"] += 1

    n["island_mentions"] = 0
    for m in read_jsonl(d / "mentions.jsonl"):
        if m["gkg_id"] not in articles:
            continue
        p = m.get("point") or [None, None]
        cur.execute(
            """INSERT INTO island_mentions
               (gkg_id, date, island_id, level, name_zh, island_group, coastline_index,
                point_lon, point_lat, raw_name, raw_name_zh, matched_by, countries, mention, role)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (m["gkg_id"], to_dt(m.get("date")), m["id"], m["level"], m["name_zh"], m["group"],
             m.get("coastline_index"), p[0], p[1], m.get("raw_name"), m.get("raw_name_zh"),
             m["matched_by"], js(m.get("countries")), m.get("mention"), m.get("role")),
        )
        n["island_mentions"] += 1

    n["vessel_mentions"] = 0
    for m in read_jsonl(d / "vessel_mentions.jsonl"):
        if m["gkg_id"] not in articles:
            continue
        cur.execute(
            """INSERT INTO vessel_mentions
               (gkg_id, date, vessel_id, raw_name, raw_name_zh, matched_by, countries, mention, role)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (m["gkg_id"], to_dt(m.get("date")), m.get("vessel_id"), m.get("raw_name"),
             m.get("raw_name_zh"), m["matched_by"], js(m.get("countries")),
             m.get("mention"), m.get("role")),
        )
        n["vessel_mentions"] += 1

    n["vessel_person_relations"] = 0
    for rel in read_jsonl(d / "vessel_person_relations.jsonl"):
        if rel["gkg_id"] not in articles:
            continue
        cur.execute(
            """INSERT INTO vessel_person_relations
               (gkg_id, vessel_id, vessel_raw_name, vessel_raw_name_zh, vessel_matched,
                person_name, person_name_zh, person_role, person_countries, distance,
                vessel_mention, person_mention)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (rel["gkg_id"], rel.get("vessel_id"), rel.get("vessel_raw_name"),
             rel.get("vessel_raw_name_zh"), rel.get("vessel_matched", False),
             rel.get("person_name"), rel.get("person_name_zh"), rel.get("person_role"),
             js(rel.get("person_countries")), rel.get("distance"),
             rel.get("vessel_mention"), rel.get("person_mention")),
        )
        n["vessel_person_relations"] += 1

    skipped = len(articles) - n["articles"]
    print(f"{day}：" + "，".join(f"{k} {v}" for k, v in n.items())
          + f"（{skipped} 篇无抽取结果未导入）")
    if missing:
        print(f"  注意：entities.jsonl 里有 {missing} 篇不在 articles.jsonl，已跳过")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=3306)
    ap.add_argument("--user", default="root")
    ap.add_argument("--database", default="gdelt_scs")
    ap.add_argument("--start", default=START_DATE)
    ap.add_argument("--end", default=END_DATE)
    args = ap.parse_args()

    password = os.environ.get("MYSQL_PWD") or getpass.getpass(f"MySQL {args.user} 密码：")
    conn = pymysql.connect(host=args.host, port=args.port, user=args.user, password=password,
                           database=args.database, charset="utf8mb4")
    try:
        with conn.cursor() as cur:
            print(f"vessels：{import_vessels(cur)} 艘")
            conn.commit()
            start, end = parse_date(args.start), parse_date(args.end)
            for i in range((end - start).days + 1):
                import_day(cur, f"{start + timedelta(days=i):%Y%m%d}")
                conn.commit()  # 按天提交，某天出错不影响已导入的天
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
