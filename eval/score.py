"""用人工标注给 extract_entities.py 的输出打分。

    python eval/score.py                                   # 默认 eval/20261024.jsonl 对 data/20261024/entities.jsonl
    python eval/score.py --pred data/20261024/entities.qwen3-14b.jsonl -v

标注格式（eval/<日期>.jsonl，一行一篇）：
    relevance   core / partial / none
    entities    [{name, type, aliases?, optional?}]
                optional=true 的实体抽到算对、没抽到不扣召回。

计分：
    相关性      三档准确率、混淆矩阵，以及"相关（core+partial）/ 不相关"二分的 P/R
    实体        预测的 name 或 name_zh 与标注的 name/aliases 之一归一化后相同、或一方包含另一方（至少 2 字），算命中
                精确率 = 命中数 / 预测数；召回率 = 命中的必抽实体 / 必抽实体
                标注为 none 的文章，抽出的实体全算错
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from extract_entities import norm  # noqa: E402

LEVELS = ["core", "partial", "none"]


def load(path: Path) -> dict[str, dict]:
    with path.open() as f:
        return {r["gkg_id"]: r for r in map(json.loads, f)}


def same(a: str, b: str) -> bool:
    a, b = norm(a), norm(b)
    if len(a) < 2 or len(b) < 2:
        return a == b
    return a == b or a in b or b in a


def match(pred: list[dict], gold: list[dict]) -> tuple[list, list, list]:
    """贪心一对一匹配。返回 (命中对, 多抽的预测, 漏抽的必抽实体)。"""
    hits, wrong, used = [], [], set()
    for p in pred:
        names = [p.get("name", ""), p.get("name_zh", "")]
        for i, g in enumerate(gold):
            if i in used:
                continue
            if any(same(n, a) for n in names if n for a in [g["name"], *g.get("aliases", [])]):
                used.add(i)
                hits.append((p, g))
                break
        else:
            wrong.append(p)
    missed = [g for i, g in enumerate(gold) if i not in used and not g.get("optional")]
    return hits, wrong, missed


def pct(a: int, b: int) -> str:
    return f"{a / b:6.1%}" if b else "   n/a"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", type=Path, default=HERE / "20261024.jsonl")
    ap.add_argument("--pred", type=Path, help="默认 data/<标注文件名>/entities.jsonl")
    ap.add_argument("-v", "--verbose", action="store_true", help="逐篇列出判错和多抽、漏抽的实体")
    args = ap.parse_args()
    pred_path = args.pred or HERE.parent / "data" / args.gold.stem / "entities.jsonl"

    gold, pred = load(args.gold), load(pred_path)
    missing = [k for k in gold if k not in pred]
    if missing:
        print(f"预测缺 {len(missing)} 篇：{missing[:5]}", file=sys.stderr)

    conf = Counter()
    n_pred = n_hit = n_req = n_req_hit = n_type_ok = 0
    lines = []
    for gid, g in gold.items():
        p = pred.get(gid)
        if p is None:
            continue
        conf[g["relevance"], p["relevance"]] += 1
        gold_ents = g["entities"] if g["relevance"] != "none" else []
        hits, wrong, missed = match(p["entities"], gold_ents)
        n_pred += len(p["entities"])
        n_hit += len(hits)
        n_type_ok += sum(pe["type"] == ge["type"] for pe, ge in hits)
        req = [e for e in gold_ents if not e.get("optional")]
        n_req += len(req)
        n_req_hit += len(req) - len(missed)
        if args.verbose and (g["relevance"] != p["relevance"] or wrong or missed):
            lines.append(f"\n{gid}  标注 {g['relevance']} / 预测 {p['relevance']}（{p['scs_topic']}）  {g.get('title', '')[:40]}")
            if wrong:
                lines.append("  多抽：" + "；".join(f"{e['name']}|{e['type']}" for e in wrong))
            if missed:
                lines.append("  漏抽：" + "；".join(f"{e['name']}|{e['type']}" for e in missed))
            bad_type = [(pe, ge) for pe, ge in hits if pe["type"] != ge["type"]]
            if bad_type:
                lines.append("  类型错：" + "；".join(f"{pe['name']} {pe['type']}→{ge['type']}" for pe, ge in bad_type))

    total = sum(conf.values())
    print(f"标注 {args.gold}  预测 {pred_path}  共 {total} 篇\n")
    print("相关性  行=标注 列=预测")
    print("          " + "".join(f"{c:>9}" for c in LEVELS))
    for r in LEVELS:
        print(f"{r:>9} " + "".join(f"{conf[r, c]:>9}" for c in LEVELS))
    acc = sum(conf[c, c] for c in LEVELS)
    print(f"三档准确率 {pct(acc, total)}（{acc}/{total}）")
    rel = {"core", "partial"}
    tp = sum(v for (a, b), v in conf.items() if a in rel and b in rel)
    pp = sum(v for (a, b), v in conf.items() if b in rel)
    gp = sum(v for (a, b), v in conf.items() if a in rel)
    print(f"相关/不相关  精确率 {pct(tp, pp)}  召回率 {pct(tp, gp)}\n")

    p_, r_ = (n_hit / n_pred if n_pred else 0), (n_req_hit / n_req if n_req else 0)
    f1 = 2 * p_ * r_ / (p_ + r_) if p_ + r_ else 0
    print(f"实体  精确率 {pct(n_hit, n_pred)}（{n_hit}/{n_pred}）  召回率 {pct(n_req_hit, n_req)}（{n_req_hit}/{n_req}）  F1 {f1:.3f}")
    print(f"      命中实体中类型正确 {pct(n_type_ok, n_hit)}（{n_type_ok}/{n_hit}）")
    if lines:
        print("\n".join(lines))


if __name__ == "__main__":
    main()
