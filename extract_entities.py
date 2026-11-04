"""用本地 LLM（Ollama）从正文里抽取与南海、中美菲越四国政治军事有关的实体。

GKG 自带的人名、机构是整篇文章一锅端，和南海话题对不上，翻译文章还是机翻英文。
这里让 LLM 读原文正文，只抽和话题有关的实体，每个实体要给出原文里逐字出现的片段（mention），
代码再核对 mention 是否真在正文里，对不上的算幻觉，丢进 dropped。

用法（先跑 gdelt_scs.py 和 fetch_text.py，再启动 ollama serve）：
  python extract_entities.py
  python extract_entities.py --start 2026-10-24 --end 2026-10-24 --model qwen3:8b
  python extract_entities.py --force        # 已抽过的也重抽（改了 prompt 之后用）
读 data/<YYYYMMDD>/articles.jsonl、texts.jsonl，输出同目录的 entities.jsonl，一行一篇，
字段见 README.md。边抽边写，中途停掉重跑会跳过已抽过的文章。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import unicodedata
from datetime import timedelta
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gdelt_scs import END_DATE, SCS_KEYWORD_RE, START_DATE, parse_date  # noqa: E402

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_MODEL = "qwen3:8b"
MAX_CHARS = 8000   # 正文截断长度。中文约 1 字 1 token，越南文更省；实测 8000 字的 prompt 不超过 5k token
PASSAGE_RADIUS = 150     # 关键词片段前后各取多少字
MAX_PASSAGE_CHARS = 1500  # 关键词片段总长上限
NUM_CTX = 10240    # 上下文窗口。开到 16k 时 KV 缓存挤占显存，8B 模型只能放 30/37 层到 GPU
PARA_ADJ = 1       # partial 文章的实体要落在南海段落前后几段内。eval 上 0 段召回掉 5 个，1 段掉 3 个，2 段和 1 段一样

# 实体类型，标签体系还在探索，改这里就行
ENTITY_TYPES = {
    "person": "人物：官员、军官、发言人、学者等具体的人",
    "government": "政府机构、外交部门、国际组织、政党。国家本身（中国、菲律宾、日本）不算，不要抽",
    "military_unit": "军队、海警、执法机构及其下属单位，如解放军南部战区、菲律宾海警、美国第七舰队。具体某艘舰不算，归 vessel",
    "vessel": ("有名字或舷号的单艘舰船，如辽宁舰、呼伦湖号、BRP Sierra Madre、海警3102船。"
               "舰型、级别（055型驱逐舰、阿武隈级）归 equipment；飞机归 equipment"),
    "maritime_feature": "岛、礁、滩、沙洲、群岛，如仁爱礁、黄岩岛、南沙群岛",
    "location": "海域、海峡、港口、军事基地等其他地点",
    "equipment": "武器装备型号：飞机、导弹、无人机、雷达等",
    "operation": "军事演习、巡航、行动的名称，如利剑-2026、肩并肩演习",
    "document": "条约、协议、声明、法律、仲裁裁决，如《联合国海洋法公约》、南海仲裁案、南海行为准则",
}
COUNTRIES = ["CN", "US", "PH", "VN", "OTHER"]
# 先让模型给提到南海的内容归类，再由代码定相关性：只判 relevance 时，8B 模型常把海洋科研、天气、
# 架空历史也判成相关，尽管它自己写的 summary 都说了"不涉及军事外交"
SCS_TOPICS = {
    "military": "军事：舰机活动、演习、部署、军购、军事合作",
    "law_enforcement": "海警、渔政等海上执法，渔民被扣、对峙",
    "diplomacy": "外交、主权声索、国际法、联合声明、行为准则、仲裁",
    "politics": "国内政治、议会、选举里讨论南海政策",
    "weather": "天气、台风、气候",
    "science": "海洋科研、考察、科学装置",
    "economy": "商业、展会、企业、渔业生产、能源开发、旅游",
    "history_fiction": "历史回顾、小说、架空或虚构内容",
    "military_education": "部队内部学习、政治教育，南海只作为部队所在地出现",
    "namesake": "同名地名或机构：佛山南海区、南海网、南海路、日本南海海槽等",
    "no_mention": "正文根本没有讲南海",
}
RELEVANT_TOPICS = {"military", "law_enforcement", "diplomacy", "politics"}
RELEVANCE = {
    "core": "文章主题就是上述话题",
    "partial": "主题是别的（双边关系、军购、区域外交等），但有专门的句子或段落讲上述话题，如联合声明里的南海段落",
    "none": ("没有讲上述话题，或者只是同名、顺带提到。顺带提到包括：南海只作为背景一句带过（如'南海争端使军队现代化更迫切'）、"
             "和东海台海等并列在一个清单里、只出现在图片说明或历史回顾里"),
}

SYSTEM_PROMPT = f"""你是南海态势分析员，负责从新闻正文中抽取实体。

只关心这个话题：南海及其岛礁，涉及中国、美国、菲律宾、越南，且属于政治、外交、军事、海上执法范畴。

先判断 scs_topic：文章里讲到南海的那部分内容属于哪一类（只能取下列英文键，有多类时取最主要的）：
{chr(10).join(f"- {k}：{v}" for k, v in SCS_TOPICS.items())}

再判断 relevance（只能取下列英文键）：
{chr(10).join(f"- {k}：{v}" for k, v in RELEVANCE.items())}
scs_topic 不是 military / law_enforcement / diplomacy / politics 的，relevance 一律是 none。

再抽实体：
- core：抽全文中与话题有关的实体
- partial：只抽讲南海话题的那几句、那几段里的实体，其余部分的不要抽
- none：entities 输出空列表
即使在相关文章里，也不要抽与南海无关的实体（如对台军售清单里与南海无关的武器、其他地区的事）。
不要抽没有专名的泛称：只写职务没写人名的（菲律宾国防部长、外交部发言人）、泛指的舰机（海警船、日方舰艇、航母）、
媒体（纽约时报）、大片海域（西太平洋）。有人名就抽人名，如"国防部长特奥多罗"抽"特奥多罗"。

实体类型（type 只能取下列英文键）：
{chr(10).join(f"- {k}：{v}" for k, v in ENTITY_TYPES.items())}

每个实体输出：
- name：实体在原文中的写法
- name_zh：中文规范名称（原文是中文就照抄；外文译成通用中文译名，不确定就音译）
- type：上面的类型键
- countries：实体所属或相关的国家，取 CN/US/PH/VN/OTHER
- mention：正文中逐字出现、包含该实体的一小段原文（10～60 字），必须原样复制，不要改写、翻译或拼接
- role：不超过 25 字的中文，说明它在文中做了什么或与南海话题的关系

另外给出 summary：一句中文概括文章与南海话题相关的内容；none 就写不相关的原因。
同一实体只输出一次。"""

SCHEMA = {
    "type": "object",
    "properties": {
        "scs_topic": {"type": "string", "enum": list(SCS_TOPICS)},
        "relevance": {"type": "string", "enum": list(RELEVANCE)},
        "summary": {"type": "string"},
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "name_zh": {"type": "string"},
                    "type": {"type": "string", "enum": list(ENTITY_TYPES)},
                    "countries": {"type": "array", "items": {"type": "string", "enum": COUNTRIES}},
                    "mention": {"type": "string"},
                    "role": {"type": "string"},
                },
                "required": ["name", "name_zh", "type", "countries", "mention", "role"],
            },
        },
    },
    "required": ["scs_topic", "relevance", "summary", "entities"],
}


# 国家本身和"南海"这个话题本身不算实体：几乎每篇都有，不带信息。prompt 里说了模型也常照抽，这里在代码里滤掉
STOP_NAMES_RAW = [
    "中国", "中國", "美国", "美國", "菲律宾", "菲律賓", "越南", "日本", "台湾", "臺灣", "台灣",
    "马来西亚", "馬來西亞", "澳大利亚", "印度", "俄罗斯", "韩国", "比利时", "新西兰",
    "China", "United States", "U.S.", "US", "America", "Philippines", "Vietnam", "Viet Nam", "Việt Nam",
    "Japan", "Taiwan", "Malaysia", "Australia", "India", "Russia", "Belgium", "New Zealand",
    "南海", "南中国海", "南中國海", "South China Sea", "Biển Đông", "남중국해",
]


QUOTES_RE = re.compile(r"[\s\"'“”‘’「」『』《》〈〉«»]+")


def norm(s: str) -> str:
    """核对 mention 用：全半角统一、去空白和引号书名号、小写。
    模型复制原文时常把全角标点换成半角，或者去掉舰名外面的引号（“米格尔·马尔瓦尔”号 → 米格尔·马尔瓦尔号）。"""
    return QUOTES_RE.sub("", unicodedata.normalize("NFKC", s)).lower()


STOP_NAMES = {norm(n) for n in STOP_NAMES_RAW}


def ground(entities: list[dict], text: str) -> tuple[list[dict], list[dict]]:
    """mention 在正文里找得到的保留；mention 对不上但 name 在正文里的也保留，标 grounded=name；都找不到的丢弃。"""
    t = norm(text)
    kept, dropped, seen = [], [], set()
    for e in entities:
        key = (norm(e.get("name", "")), e.get("type"))
        if (len(key[0]) < 2 or key in seen or key[0] in STOP_NAMES
                or norm(e.get("name_zh", "")) in STOP_NAMES):
            continue
        seen.add(key)
        if e.get("mention") and norm(e["mention"]) in t:
            kept.append({**e, "grounded": "mention"})
        elif norm(e["name"]) in t:
            kept.append({**e, "grounded": "name"})
        else:
            dropped.append(e)
    return kept, dropped


def text_key(text: str) -> str:
    return hashlib.sha1(norm(text).encode()).hexdigest()


# 抽实体阶段额外认的南海写法。gdelt_scs.py 的 SCS_KEYWORD_RE 用于选文章，不在那里加，免得改变选文结果。
# 马来文、俄文的南海；东沙岛（东沙群岛的主岛，单写"东沙"多半是街道名，所以要带"岛"）。
EXTRA_SCS_RE = re.compile(r"laut china selatan|южно-китайск\w*\s+мор|東沙島|东沙岛", re.IGNORECASE)


def scs_hits(text: str) -> list[re.Match]:
    return sorted([*SCS_KEYWORD_RE.finditer(text), *EXTRA_SCS_RE.finditer(text)], key=lambda m: m.start())


def in_scs_paragraphs(entities: list[dict], text: str) -> tuple[list[dict], list[dict]]:
    """partial 文章只保留出现在南海段落（命中关键词的段落及前后各 PARA_ADJ 段）里的实体。
    prompt 里要求 partial 只抽南海那几段，8B 模型仍常把全文实体抽出来，如对台军售的整张武器清单。
    实体在正文里出现多次时，任一次落在南海段落就保留；正文里找不到的（只在标题里）也保留。"""
    raw = text.split("\n")
    ok = {j for i, p in enumerate(raw) if scs_hits(p) for j in range(i - PARA_ADJ, i + PARA_ADJ + 1)}
    paras = [norm(p) for p in raw]
    kept, out = [], []
    for e in entities:
        keys = [k for k in (norm(e.get("mention") or ""), norm(e["name"]), norm(e.get("name_zh") or "")) if len(k) >= 2]
        idx = [i for i, p in enumerate(paras) if any(k in p for k in keys)]
        (kept if not idx or any(i in ok for i in idx) else out).append(e)
    return kept, out


def key_passages(text: str) -> list[str]:
    """正文里命中南海关键词的片段（关键词前后各 PASSAGE_RADIUS 字，重叠的合并）。
    联合声明这类长文里，南海只占中间一段，8B 模型通读全文时常漏看，判成不相关。"""
    spans: list[list[int]] = []
    for m in scs_hits(text):
        s, e = max(0, m.start() - PASSAGE_RADIUS), min(len(text), m.end() + PASSAGE_RADIUS)
        if spans and s <= spans[-1][1]:
            spans[-1][1] = e
        else:
            spans.append([s, e])
    out, total = [], 0
    for s, e in spans:
        if total >= MAX_PASSAGE_CHARS:
            break
        out.append(text[s:e].replace("\n", " "))
        total += e - s
    return out


def call_llm(model: str, title: str, text: str) -> tuple[dict, dict]:
    user = f"标题：{title}\n\n"
    if passages := key_passages(text):
        user += ("关键词片段（代码按\"南海\"等字样机械摘出，只是为了防止长文里漏看，不代表文章相关。"
                 "片段讲的若是天气、科研、商业、历史、部队学习或同名地名，照样判 none）：\n"
                 + "\n".join(f"- …{p}…" for p in passages) + "\n\n")
    user += f"正文：\n{text[:MAX_CHARS]}"
    resp = requests.post(OLLAMA_URL, timeout=600, json={
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}],
        "format": SCHEMA,
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_ctx": NUM_CTX},
    })
    resp.raise_for_status()
    d = resp.json()
    stats = {"prompt_tokens": d.get("prompt_eval_count"), "output_tokens": d.get("eval_count")}
    return json.loads(d["message"]["content"]), stats


def run(ymd: str, model: str, force: bool, out_name: str = "entities.jsonl") -> None:
    day_dir = HERE / "data" / ymd
    if not (day_dir / "texts.jsonl").exists():
        print(f"{ymd}：没有 texts.jsonl，先跑 fetch_text.py", file=sys.stderr)
        return
    articles = {a["gkg_id"]: a for a in map(json.loads, (day_dir / "articles.jsonl").open(encoding="utf-8"))}
    texts = [json.loads(l) for l in (day_dir / "texts.jsonl").open(encoding="utf-8")]
    out_path = day_dir / out_name
    done: dict[str, dict] = {}
    if out_path.exists() and not force:
        done = {r["gkg_id"]: r for r in map(json.loads, out_path.open(encoding="utf-8"))}
    todo = [t for t in texts if t["status"] == "ok" and t["gkg_id"] not in done]
    print(f"{ymd}：有正文 {sum(t['status'] == 'ok' for t in texts)} 篇，已抽 {len(done)} 篇，待抽 {len(todo)} 篇")

    # 同一篇稿子常被多个站点转载，正文完全相同的只抽一次，后面的直接复用结果，标 dup_of
    by_text = {text_key(t["text"]): r for t in texts for r in [done.get(t["gkg_id"])] if r and not r.get("dup_of")}
    with out_path.open("w" if force or not done else "a", encoding="utf-8") as fh:
        for i, t in enumerate(todo, 1):
            a = articles[t["gkg_id"]]
            base = {"gkg_id": a["gkg_id"], "url": a["url"], "title": a["title"], "source_lang": a["source_lang"]}
            if (prev := by_text.get(text_key(t["text"]))) is not None:
                rec = {**prev, **base, "dup_of": prev["gkg_id"], "seconds": 0}
                print(f"  [{i}/{len(todo)}] 正文与 {prev['gkg_id']} 相同，复用结果 {a['title'][:40]}")
            else:
                t0 = time.time()
                try:
                    result, stats = call_llm(model, a["title"], t["text"])
                except (requests.RequestException, json.JSONDecodeError, KeyError) as e:
                    print(f"  [{i}/{len(todo)}] 失败 {a['url']}: {e}", file=sys.stderr)
                    continue
                kept, dropped = ground(result.get("entities", []), a["title"] + "\n" + t["text"])
                topic, relevance = result.get("scs_topic"), result.get("relevance")
                if topic not in RELEVANT_TOPICS:
                    relevance = "none"
                off_topic = []
                if relevance == "partial":
                    kept, off_topic = in_scs_paragraphs(kept, t["text"])
                rec = {
                    **base, "model": model, "scs_topic": topic, "relevance": relevance, "relevant": relevance in ("core", "partial"),
                    "summary": result.get("summary"), "entities": kept if relevance != "none" else [],
                    "dropped": dropped, "off_topic": off_topic, "truncated": t["chars"] > MAX_CHARS,
                    "seconds": round(time.time() - t0, 1), **stats,
                }
                by_text[text_key(t["text"])] = rec
                print(f"  [{i}/{len(todo)}] {rec['seconds']}s {topic}/{relevance} "
                      f"实体 {len(rec['entities'])}（丢弃 {len(dropped)}） {a['title'][:40]}", flush=True)
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default=START_DATE)
    ap.add_argument("--end", default=END_DATE)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--force", action="store_true", help="已抽过的文章也重抽")
    ap.add_argument("--out", default="entities.jsonl", help="输出文件名（放在 data/<日期>/ 下），对比实验时用")
    args = ap.parse_args()
    start, end = parse_date(args.start), parse_date(args.end)
    for i in range((end - start).days + 1):
        run(f"{start + timedelta(days=i):%Y%m%d}", args.model, args.force, args.out)


if __name__ == "__main__":
    main()
