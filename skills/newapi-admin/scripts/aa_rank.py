#!/usr/bin/env python3
"""aa_rank.py — 抓 Artificial Analysis LLM 排行榜，只输出开放权重模型的智能分排名。

用法:
  python3 aa_rank.py [--top N] [--json]

输出: 名次 模型 智能分（同分并列，按分数降序）
开放权重家族按 newapi-admin 技能的已知清单过滤。
"""
import json
import re
import sys
import urllib.request
import html as H

URL = "https://artificialanalysis.ai/zh/leaderboards/models?weights=open&status=all"
FAMILIES = [
    "Kimi", "DeepSeek", "GLM", "MiniMax", "Step", "Qwen", "Mistral",
    "MiMo", "Nemotron", "Gemma", "Llama", "Phi", "Hermes", "Seed",
    "Yi ", "Baichuan", "InternLM", "Hunyuan", "Ernie", "Ling", "Granite",
    "Olmo", "Falcon", "DBRX", "Jamba", "K2",
]
# 明显闭源/旗舰后缀，不要
CLOSED_HINT = re.compile(r"(max|pro|ultra|omni|thinking)\s*$", re.I)


def fetch() -> str:
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")


def txt(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", H.unescape(s)).strip()


def main() -> None:
    top = 15
    as_json = "--json" in sys.argv
    for i, a in enumerate(sys.argv):
        if a == "--top" and i + 1 < len(sys.argv):
            top = int(sys.argv[i + 1])
    raw = fetch()
    tb = re.search(r"<tbody[^>]*>(.*?)</tbody>", raw, re.S)
    body = tb.group(1) if tb else raw
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)
    models = []
    for r in rows:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
        if len(cells) < 2:
            continue
        name = txt(cells[0])
        score = txt(cells[1]).split()[0] if txt(cells[1]) else ""
        if not re.fullmatch(r"\d+(\.\d+)?", score or ""):
            continue
        models.append({"name": name, "score": float(score)})
    seen, open_models = set(), []
    for m in models:
        if any(f.lower() in m["name"].lower() for f in FAMILIES) and m["name"] not in seen:
            seen.add(m["name"]); open_models.append(m)
    # 同分并列
    open_models.sort(key=lambda m: -m["score"])
    ranked, rank = [], 0
    prev = None
    for i, m in enumerate(open_models):
        if m["score"] != prev:
            rank = i + 1
            prev = m["score"]
        ranked.append({**m, "rank": rank})
    if as_json:
        print(json.dumps(ranked, ensure_ascii=False, indent=2))
    else:
        print(f"开放权重模型 {len(open_models)} 个（共 {len(models)} 个模型）")
        for m in ranked[:top]:
            print(f"{m['rank']:>2}. {m['name']}  {m['score']:g}")


if __name__ == "__main__":
    main()
