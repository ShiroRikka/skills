#!/usr/bin/env python3
"""aa_rank.py — Artificial Analysis 开放权重模型智能分排名。

从榜单页面的 RSC 数据载荷里解析每个模型的 isOpenWeights 与精确 intelligenceIndex，
比解析 HTML 表格更可靠（表格只显示取整分数且混入闭源模型）。

用法:
  python3 aa_rank.py [--top N] [--json] [--refresh]
"""
import json
import os
import re
import sys
import time
import urllib.request

URL = "https://artificialanalysis.ai/zh/leaderboards/models?weights=open&status=all"
CACHE = os.path.expanduser(os.environ.get("AA_CACHE_FILE", "~/.cache/newapi-admin/aa_models.json"))
TTL = 1800

_MODEL_RE = re.compile(
    r'"name":"([^"]+)"[^{}]*?"isReasoning":(?:true|false),"isOpenWeights":(true|false),'
    r'"parameters":(?:null|[\d.]+),"priceClass":(?:null|"[^"]*"),"modelCreatorName":"([^"]*)"'
    r'.*?"intelligenceIndex":(null|[\d.]+)',
    re.S,
)
_SUFFIX = re.compile(r"(xhigh|nonreasoning|preview|thinking|max|high|medium|low)$")


def core(name: str) -> str:
    n = name.lower().split("/")[-1]
    n = re.sub(r":[a-z]+$", "", n)
    n = re.sub(r"[^a-z0-9]", "", n)
    while True:
        m = _SUFFIX.search(n)
        if not m or n == m.group(1):
            break
        n = n[: m.start()]
    return n


def fetch(refresh: bool = False):
    if not refresh and os.path.exists(CACHE):
        try:
            data = json.load(open(CACHE))
            if time.time() - data.get("fetched_at", 0) < TTL:
                return data["models"]
        except Exception:
            pass
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
    raw = raw.replace('\\"', '"')
    models = []
    for m in _MODEL_RE.finditer(raw):
        name, openw, creator, score = m.group(1), m.group(2) == "true", m.group(3), m.group(4)
        if score == "null":
            continue
        models.append(
            {
                "name": name,
                "creator": creator,
                "open": openw,
                "score": round(float(score), 1),
                "core": core(name),
            }
        )
    # 同一模型的不同推理档合并，取最高分
    best = {}
    for m in models:
        k = m["core"]
        if k not in best or (m["score"] or 0) > (best[k]["score"] or 0):
            best[k] = m
    models = sorted(best.values(), key=lambda m: -(m["score"] or 0))
    # 同分并列
    rank, prev, ranked = 0, None, []
    for i, m in enumerate(models):
        if m["score"] != prev:
            rank = i + 1
            prev = m["score"]
        ranked.append({**m, "rank": rank})
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump({"fetched_at": time.time(), "models": ranked}, open(CACHE, "w"), ensure_ascii=False)
    return ranked


def main():
    top, as_json, refresh = 15, "--json" in sys.argv, "--refresh" in sys.argv
    open_only = "--open-only" in sys.argv
    if "--top" in sys.argv:
        top = int(sys.argv[sys.argv.index("--top") + 1])
    models = fetch(refresh)
    if open_only:
        models = [m for m in models if m["open"]]
        rank, prev = 0, None
        for i, m in enumerate(models):
            if m["score"] != prev:
                rank, prev = i + 1, m["score"]
            m["rank"] = rank
    if as_json:
        print(json.dumps(models, ensure_ascii=False, indent=2))
        return
    label = "开放权重" if open_only else "全部（含闭源）"
    print(f"{label}模型 {len(models)} 个（已去重、精确分）")
    for m in models[:top]:
        flag = "开放" if m["open"] else "闭源"
        print(f"{m['rank']:>2}. {m['name']}  {m['score']}  [{m['creator']}·{flag}]")


if __name__ == "__main__":
    main()
