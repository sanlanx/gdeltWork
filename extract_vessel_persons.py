"""抽取与舰船相关的人物关系。

从 entities.jsonl 和 vessel_mentions.jsonl 读取，找出与舰船在同一篇文章、
且 mention 临近（距离阈值内）的人物，输出关系。

用法（先跑 extract_entities.py 和 normalize_vessels.py）：
  python extract_vessel_persons.py
  python extract_vessel_persons.py --start 2026-10-24 --end 2026-10-24
输出到 data/<YYYYMMDD>/vessel_person_relations.jsonl，字段：
  gkg_id, vessel_id, vessel_raw_name, person_name, person_name_zh,
  person_role, distance（mention 之间的字符距离），vessel_mention, person_mention
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gdelt_scs import END_DATE, START_DATE, parse_date  # noqa: E402

# mention 距离阈值：两个 mention 中心点距离小于此值认为相关
MAX_DISTANCE = 300  # 字符数，约一段话的长度


def find_mention_pos(text: str, mention: str) -> tuple[int, int] | None:
    """找 mention 在 text 中的位置，返回 (start, end)，找不到返回 None。"""
    if not mention or not text:
        return None
    # 简化匹配：去掉前后空白，找子串
    mention_clean = mention.strip()
    idx = text.find(mention_clean)
    if idx >= 0:
        return idx, idx + len(mention_clean)
    # 可能 LLM 返回的 mention 有轻微变形，试试模糊匹配（前50字）
    if len(mention_clean) > 50:
        prefix = mention_clean[:50]
        idx = text.find(prefix)
        if idx >= 0:
            return idx, idx + len(mention_clean)
    return None


def run(day: str) -> None:
    d = HERE / "data" / day
    entities_file = d / "entities.jsonl"
    vessel_mentions_file = d / "vessel_mentions.jsonl"
    texts_file = d / "texts.jsonl"

    if not entities_file.exists():
        print(f"{day}：没有 entities.jsonl，跳过")
        return
    if not vessel_mentions_file.exists():
        print(f"{day}：没有 vessel_mentions.jsonl，跳过")
        return
    if not texts_file.exists():
        print(f"{day}：没有 texts.jsonl，跳过")
        return

    # 读取正文
    texts = {}
    for line in texts_file.open(encoding="utf-8"):
        t = json.loads(line)
        if t.get("status") == "ok":
            texts[t["gkg_id"]] = t["text"]

    # 读取舰船提及
    vessel_mentions = {}
    for line in vessel_mentions_file.open(encoding="utf-8"):
        m = json.loads(line)
        gkg_id = m["gkg_id"]
        if gkg_id not in vessel_mentions:
            vessel_mentions[gkg_id] = []
        vessel_mentions[gkg_id].append(m)

    # 读取人物实体
    person_entities = {}
    for line in entities_file.open(encoding="utf-8"):
        r = json.loads(line)
        gkg_id = r["gkg_id"]
        persons = [e for e in r.get("entities", []) if e["type"] == "person"]
        if persons:
            person_entities[gkg_id] = persons

    # 匹配关系
    relations = []
    matched_articles = set(vessel_mentions.keys()) & set(person_entities.keys())

    for gkg_id in matched_articles:
        text = texts.get(gkg_id, "")
        if not text:
            continue

        vessels = vessel_mentions[gkg_id]
        persons = person_entities[gkg_id]

        # 为每个舰船和人物找 mention 位置
        vessel_positions = []
        for v in vessels:
            pos = find_mention_pos(text, v.get("mention", ""))
            if pos:
                vessel_positions.append((v, pos))

        person_positions = []
        for p in persons:
            pos = find_mention_pos(text, p.get("mention", ""))
            if pos:
                person_positions.append((p, pos))

        # 计算距离，找出临近的
        for vessel, v_pos in vessel_positions:
            v_center = (v_pos[0] + v_pos[1]) // 2

            for person, p_pos in person_positions:
                p_center = (p_pos[0] + p_pos[1]) // 2
                distance = abs(v_center - p_center)

                if distance <= MAX_DISTANCE:
                    relations.append({
                        "gkg_id": gkg_id,
                        "vessel_id": vessel.get("vessel_id"),
                        "vessel_raw_name": vessel.get("raw_name"),
                        "vessel_raw_name_zh": vessel.get("raw_name_zh"),
                        "vessel_matched": vessel.get("vessel_id") is not None,
                        "person_name": person.get("name"),
                        "person_name_zh": person.get("name_zh"),
                        "person_role": person.get("role"),
                        "person_countries": person.get("countries", []),
                        "distance": distance,
                        "vessel_mention": vessel.get("mention"),
                        "person_mention": person.get("mention"),
                    })

    # 输出
    out_file = d / "vessel_person_relations.jsonl"
    with out_file.open("w", encoding="utf-8") as fh:
        for rel in relations:
            fh.write(json.dumps(rel, ensure_ascii=False) + "\n")

    print(f"{day}：找到 {len(relations)} 对舰船-人物关系，"
          f"涉及 {len({r['gkg_id'] for r in relations})} 篇文章")

    # 统计
    if relations:
        matched_vessels = sum(1 for r in relations if r["vessel_matched"])
        print(f"  其中 {matched_vessels} 对的舰船已对上名录，"
              f"{len(relations) - matched_vessels} 对的舰船未对上")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default=START_DATE)
    ap.add_argument("--end", default=END_DATE)
    args = ap.parse_args()
    start, end = parse_date(args.start), parse_date(args.end)
    for i in range((end - start).days + 1):
        run(f"{start + timedelta(days=i):%Y%m%d}")


if __name__ == "__main__":
    main()
