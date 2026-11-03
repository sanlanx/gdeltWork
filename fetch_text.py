"""抓 gdelt_scs.py 选中文章的原网页，抽出正文，给后面的实体抽取用。

GKG 只有标题，没有正文，要另外请求原网页。正文用 trafilatura 从 HTML 里抽，原文语言，不翻译。

用法：
  python gdelt/fetch_text.py                      # 默认取 gdelt_scs.py 里的 START_DATE～END_DATE
  python gdelt/fetch_text.py --start 2026-10-24 --end 2026-10-24
  python gdelt/fetch_text.py --proxy http://127.0.0.1:7897   # 境外站点直连不通时走代理
读 gdelt/data/<YYYYMMDD>/articles.jsonl，输出同目录的 texts.jsonl，一行一篇：
  gkg_id、url、status（ok / http_<码> / error / empty）、text、chars
原网页缓存在 gdelt/raw/<YYYYMMDD>/html/，重跑不再请求；失败的不缓存，重跑会再试。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import requests
import trafilatura

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gdelt_scs import END_DATE, START_DATE, parse_date  # noqa: E402

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0 Safari/537.36")
MIN_CHARS = 80  # 抽出来比这短的多半是导航、版权声明，算没抽到


def fetch_html(url: str, cache_dir: Path, proxies: dict | None) -> tuple[str, str | None]:
    """返回 (状态, HTML)。成功的写缓存。"""
    path = cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if path.exists():
        return "ok", path.read_text(encoding="utf-8")
    try:
        resp = requests.get(url, headers={"User-Agent": UA}, timeout=30, proxies=proxies)
    except requests.RequestException as e:
        print(f"  请求失败 {url}: {type(e).__name__}", file=sys.stderr)
        return "error", None
    if resp.status_code != 200:
        return f"http_{resp.status_code}", None
    # 中文站点常常不在响应头里写编码，requests 会退回 ISO-8859-1，这时按内容猜
    if resp.encoding is None or resp.encoding.lower() == "iso-8859-1":
        resp.encoding = resp.apparent_encoding
    html = resp.text
    path.write_text(html, encoding="utf-8")
    return "ok", html


def run(ymd: str, workers: int, proxies: dict | None) -> None:
    src = HERE / "data" / ymd / "articles.jsonl"
    if not src.exists():
        print(f"{ymd}：没有 {src}，先跑 gdelt_scs.py", file=sys.stderr)
        return
    articles = [json.loads(l) for l in src.open(encoding="utf-8")]
    cache_dir = HERE / "raw" / ymd / "html"
    cache_dir.mkdir(parents=True, exist_ok=True)

    def process(a: dict) -> dict:
        status, html = fetch_html(a["url"], cache_dir, proxies)
        text = ""
        if html:
            text = trafilatura.extract(html, url=a["url"], include_comments=False,
                                       include_tables=False, favor_precision=True) or ""
            if len(text) < MIN_CHARS:
                status = "empty"
        return {"gkg_id": a["gkg_id"], "url": a["url"], "status": status,
                "text": text, "chars": len(text)}

    with ThreadPoolExecutor(workers) as pool:
        out = list(pool.map(process, articles))

    tmp = HERE / "data" / ymd / "texts.jsonl.part"
    with tmp.open("w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.rename(tmp.with_suffix(""))
    ok = sum(r["status"] == "ok" for r in out)
    print(f"{ymd}：{len(out)} 篇，抽到正文 {ok} 篇，"
          f"失败 {dict((s, sum(r['status'] == s for r in out)) for s in sorted({r['status'] for r in out} - {'ok'}))}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default=START_DATE)
    ap.add_argument("--end", default=END_DATE)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--proxy", help="HTTP 代理，如 http://127.0.0.1:7897；不填则直连（或用环境变量 HTTPS_PROXY）")
    args = ap.parse_args()
    proxies = {"http": args.proxy, "https": args.proxy} if args.proxy else None
    start, end = parse_date(args.start), parse_date(args.end)
    for i in range((end - start).days + 1):
        run(f"{start + timedelta(days=i):%Y%m%d}", args.workers, proxies)


if __name__ == "__main__":
    main()
