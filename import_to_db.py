"""导入 JSONL 数据到 MySQL。

依赖：pip install pymysql
用法：
  python import_to_db.py --host localhost --user root --password xxx --database gdelt_scs
  python import_to_db.py --start 2026-10-24 --end 2026-10-24  # 指定日期范围
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

import pymysql

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gdelt_scs import END_DATE, START_DATE, parse_date  # noqa: E402


def connect_db(host: str, user: str, password: str, database: str) -> pymysql.Connection:
    """连接数据库。"""
    return pymysql.connect(
        host=host,
        user=user,
        password=password,
        database=database,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
    )


def import_articles(conn: pymysql.Connection, day: str) -> int:
    """导入 articles.jsonl。"""
    path = HERE / "data" / day / "articles.jsonl"
    if not path.exists():
        print(f"  跳过 articles.jsonl（不存在）")
        return 0

    with conn.cursor() as cur:
        count = 0
        for line in path.open(encoding="utf-8"):
            a = json.loads(line)
            cur.execute(
                """INSERT INTO articles
                   (gkg_id, date, url, title, source, source_lang, countries, relevance, scs_topic,
                    summary, model, word_count, tone)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE
                   date=VALUES(date), url=VALUES(url), title=VALUES(title),
                   relevance=VALUES(relevance), scs_topic=VALUES(scs_topic)""",
                (
                    a["gkg_id"], a.get("date"), a["url"], a["title"],
                    a.get("source"), a.get("source_lang"),
                    json.dumps(a.get("countries", [])),
                    a.get("relevance"), a.get("scs_topic"),
                    a.get("summary"), a.get("model"),
                    a.get("word_count"), a.get("tone"),
                ),
            )
            count += 1
        conn.commit()
    print(f"  articles: {count} 条")
    return count


def import_entities(conn: pymysql.Connection, day: str) -> int:
    """导入 entities.jsonl（原始实体）。"""
    path = HERE / "data" / day / "entities.jsonl"
    if not path.exists():
        print(f"  跳过 entities.jsonl（不存在）")
        return 0

    with conn.cursor() as cur:
        # 先删除该天的旧数据（避免重复）
        cur.execute("DELETE FROM entities WHERE gkg_id IN (SELECT gkg_id FROM articles WHERE DATE(date) = %s)", (day[:10],))

        count = 0
        for line in path.open(encoding="utf-8"):
            r = json.loads(line)
            for ent in r.get("entities", []):
                cur.execute(
                    """INSERT INTO entities
                       (gkg_id, entity_type, name, name_zh, countries, mention, role)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                    (
                        r["gkg_id"], ent["type"], ent.get("name"), ent.get("name_zh"),
                        json.dumps(ent.get("countries", [])),
                        ent.get("mention"), ent.get("role"),
                    ),
                )
                count += 1
        conn.commit()
    print(f"  entities: {count} 条")
    return count


def import_island_mentions(conn: pymysql.Connection, day: str) -> int:
    """导入 mentions.jsonl（岛礁提及）。"""
    path = HERE / "data" / day / "mentions.jsonl"
    if not path.exists():
        print(f"  跳过 mentions.jsonl（不存在）")
        return 0

    with conn.cursor() as cur:
        cur.execute("DELETE FROM island_mentions WHERE DATE(date) = %s", (day[:10],))

        count = 0
        for line in path.open(encoding="utf-8"):
            m = json.loads(line)
            cur.execute(
                """INSERT INTO island_mentions
                   (gkg_id, date, island_id, level, name_zh, island_group, coastline_index,
                    point_lon, point_lat, raw_name, raw_name_zh, matched_by, countries, mention, role)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    m["gkg_id"], m.get("date"), m["id"], m["level"], m["name_zh"], m["group"],
                    m.get("coastline_index"),
                    m["point"][0] if m.get("point") else None,
                    m["point"][1] if m.get("point") else None,
                    m.get("raw_name"), m.get("raw_name_zh"), m["matched_by"],
                    json.dumps(m.get("countries", [])),
                    m.get("mention"), m.get("role"),
                ),
            )
            count += 1
        conn.commit()
    print(f"  island_mentions: {count} 条")
    return count


def import_vessel_mentions(conn: pymysql.Connection, day: str) -> int:
    """导入 vessel_mentions.jsonl（舰船提及）。"""
    path = HERE / "data" / day / "vessel_mentions.jsonl"
    if not path.exists():
        print(f"  跳过 vessel_mentions.jsonl（不存在）")
        return 0

    with conn.cursor() as cur:
        cur.execute("DELETE FROM vessel_mentions WHERE DATE(date) = %s", (day[:10],))

        count = 0
        for line in path.open(encoding="utf-8"):
            m = json.loads(line)
            cur.execute(
                """INSERT INTO vessel_mentions
                   (gkg_id, date, vessel_id, raw_name, raw_name_zh, matched_by, countries, mention, role)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    m["gkg_id"], m.get("date"), m.get("vessel_id"),
                    m.get("raw_name"), m.get("raw_name_zh"), m["matched_by"],
                    json.dumps(m.get("countries", [])),
                    m.get("mention"), m.get("role"),
                ),
            )
            count += 1
        conn.commit()
    print(f"  vessel_mentions: {count} 条")
    return count


def import_other_mentions(conn: pymysql.Connection, day: str) -> int:
    """导入其他实体（person/equipment 等）到 other_mentions。"""
    path = HERE / "data" / day / "entities.jsonl"
    if not path.exists():
        return 0

    OTHER_TYPES = {"person", "location", "military_unit", "equipment", "government", "document"}

    with conn.cursor() as cur:
        cur.execute("DELETE FROM other_mentions WHERE DATE(date) = %s", (day[:10],))

        # 从 articles 获取日期
        cur.execute("SELECT gkg_id, date FROM articles WHERE DATE(date) = %s", (day[:10],))
        dates = {row["gkg_id"]: row["date"] for row in cur.fetchall()}

        count = 0
        for line in path.open(encoding="utf-8"):
            r = json.loads(line)
            for ent in r.get("entities", []):
                if ent["type"] not in OTHER_TYPES:
                    continue
                cur.execute(
                    """INSERT INTO other_mentions
                       (gkg_id, date, entity_type, name, name_zh, countries, mention, role)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        r["gkg_id"], dates.get(r["gkg_id"]), ent["type"],
                        ent.get("name"), ent.get("name_zh"),
                        json.dumps(ent.get("countries", [])),
                        ent.get("mention"), ent.get("role"),
                    ),
                )
                count += 1
        conn.commit()
    print(f"  other_mentions: {count} 条")
    return count


def import_day(conn: pymysql.Connection, day: str) -> None:
    """导入某一天的所有数据。"""
    print(f"\n导入 {day}:")
    import_articles(conn, day)
    import_entities(conn, day)
    import_island_mentions(conn, day)
    import_vessel_mentions(conn, day)
    import_other_mentions(conn, day)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", required=True)
    ap.add_argument("--database", default="gdelt_scs")
    ap.add_argument("--start", default=START_DATE)
    ap.add_argument("--end", default=END_DATE)
    args = ap.parse_args()

    conn = connect_db(args.host, args.user, args.password, args.database)
    print(f"已连接到 {args.host}/{args.database}")

    start, end = parse_date(args.start), parse_date(args.end)
    for i in range((end - start).days + 1):
        day = f"{start + timedelta(days=i):%Y%m%d}"
        import_day(conn, day)

    conn.close()
    print("\n导入完成")


if __name__ == "__main__":
    main()
