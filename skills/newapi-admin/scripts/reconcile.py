#!/usr/bin/env python3
"""reconcile.py — 按 Artificial Analysis 开放权重榜单对账 New API 渠道模型。

一条命令完成：并发拉上游 → 解析榜单 → 计算目标模型 → 输出计划（默认只读）/ 执行。

用法:
  python3 reconcile.py                # 只出计划（dry-run）
  python3 reconcile.py --apply        # 执行增删（每渠道一次 PUT）
  python3 reconcile.py --json         # 输出机器可读计划
  python3 reconcile.py --top 5 --concurrency 8 --refresh

规则（见 SKILL.md / references/ops-playbook.md）:
  - 范围：全部启用渠道
  - 榜单：AA 全模型智能分（闭源/开放权重都算），只用于给模型打分排序
  - 每渠道：从「上游可用」模型里按 AA 分数取前 top 个（同分并列保留），闭源开放不区分
  - :free 渠道（上游列表含任意 :free 模型）只在 :free 模型里挑，已绑定的非 :free 模型保留
  - 上游模型都对不上 AA 分数时保持现状不动
  - 已有 model_mapping 一律保留；摘除别名时自动清理其映射
  --mode global 可切回旧策略：只保留全局前 top 名次里的模型
"""
import argparse
import concurrent.futures as cf
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aa_rank import core, fetch as aa_fetch  # noqa: E402

BASE = os.environ.get("NEWAPI_BASE_URL", "").rstrip("/")
TOKEN = os.environ.get("NEWAPI_ACCESS_TOKEN", "")
UID = os.environ.get("NEWAPI_USER_ID", "1")


def die(msg, code=1):
    print(f"❌ {msg}", file=sys.stderr)
    sys.exit(code)


def req(method, path, body=None, _retry=True):
    if not BASE or not TOKEN:
        die("缺少 NEWAPI_BASE_URL / NEWAPI_ACCESS_TOKEN")
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(f"{BASE}{path}", data=data, method=method)
    r.add_header("Authorization", f"Bearer {TOKEN}" if _retry else TOKEN)
    r.add_header("New-Api-User", UID)
    r.add_header("Content-Type", "application/json")
    r.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            text = resp.read().decode()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403) and _retry:
            return req(method, path, body, False)
        die(f"HTTP {e.code} {path}: {e.read().decode(errors='replace')[:200]}")
    except urllib.error.URLError as e:
        die(f"连接失败 {path}: {e.reason}")
    j = json.loads(text)
    if isinstance(j, dict) and j.get("success") is False:
        die(f"接口报错 {path}: {j.get('message','')[:200]}")
    return j


def split(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def parse_mapping(raw):
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def all_channels():
    j = req("GET", "/api/channel/?page=1&page_size=100")
    data = j.get("data")
    if isinstance(data, dict):
        return data.get("items") or []
    return data or []


def pull_channel(c):
    """并发任务：渠道详情 + 上游模型列表。"""
    cid = c["id"]
    ch = req("GET", f"/api/channel/{cid}")["data"]
    up = req("GET", f"/api/channel/fetch_models/{cid}").get("data") or []
    if isinstance(up, dict):
        up = list(up.values())
    return cid, ch, [str(x) for x in up]


def plan_channel(ch, upstream, n, aa_by_core, mode):
    cid, name = ch["id"], ch["name"]
    bound = split(ch.get("models"))
    mapping = parse_mapping(ch.get("model_mapping"))
    real = lambda b: mapping.get(b, b)  # noqa: E731
    free_ch = any(u.endswith(":free") for u in upstream)
    cand = [u for u in upstream if (not free_ch or u.endswith(":free"))]

    # 给候选打分（同一模型多个别名只算一个名额）
    scored, seen = [], set()
    for c in cand:
        info = aa_by_core.get(core(c))
        if not info or core(c) in seen:
            continue
        seen.add(core(c))
        scored.append(info["score"] if "rank" not in info else info["score"])
    if mode == "global":
        picks = [c for c in cand if aa_by_core.get(core(c), {}).get("rank", 10**9) <= n]
        # 全局模式：榜内前 n 名 ∩ 上游
        picks = []
        for c in cand:
            info = aa_by_core.get(core(c))
            if info and info.get("rank", 10**9) <= n:
                picks.append(c)
        # 同核心去重
        seen2, uniq = set(), []
        for c in picks:
            if core(c) in seen2:
                continue
            seen2.add(core(c))
            uniq.append(c)
        picks = uniq
    else:
        # 渠道模式：本渠道可用模型里分数最高的前 n 个
        ranked = []
        for c in cand:
            info = aa_by_core.get(core(c))
            if info:
                ranked.append((info["score"], c))
        ranked.sort(key=lambda x: -x[0])
        picks, seen2 = [], set()
        for score, c in ranked:
            if core(c) in seen2:
                continue
            seen2.add(core(c))
            picks.append(c)
            if len(picks) >= n:
                break

    target = []
    for c in picks:
        hit = next((b for b in bound if core(real(b)) == core(c)), None)
        target.append(hit or c)

    if not target:  # 上游没有任何模型能对上 AA 分数：保持现状
        target = list(bound)

    if free_ch:  # 已绑定的非 :free 模型保留
        target = list(dict.fromkeys([b for b in bound if not b.endswith(":free")] + target))

    removed = [b for b in bound if b not in target]
    return {
        "id": cid,
        "name": name,
        "free": free_ch,
        "upstream": len(upstream),
        "before": bound,
        "after": target,
        "added": [x for x in target if x not in bound],
        "removed": removed,
        "fallback": None if picks else "无可用评分模型，保持现状",
        "changed": target != bound,
        "mapping": mapping,
        "raw": ch,
    }


def apply_plan(p):
    ch = dict(p["raw"])
    mp = dict(p["mapping"])
    for b in p["removed"]:
        mp.pop(b, None)
    ch["models"] = ",".join(p["after"])
    ch["model_mapping"] = json.dumps(mp, ensure_ascii=False) if mp else ""
    ch.pop("status", None)  # PUT 不接受 status
    req("PUT", "/api/channel/", ch)
    return p["id"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际执行（默认只出计划）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 计划")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--mode", choices=["channel", "global"], default="channel")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--refresh", action="store_true", help="忽略榜单缓存")
    a = ap.parse_args()
    t0 = time.time()

    aa = aa_fetch(refresh=a.refresh)
    aa_by_core = {m["core"]: m for m in aa}
    top_models = [m for m in aa if m["rank"] <= a.top]
    print_top = top_models

    chs = [c for c in all_channels() if c.get("status") == 1]
    if not chs:
        die("没有启用的渠道")

    results, errors = [], []
    with cf.ThreadPoolExecutor(max_workers=a.concurrency) as ex:
        futs = {ex.submit(pull_channel, c): c for c in chs}
        for f in cf.as_completed(futs):
            c = futs[f]
            try:
                cid, ch, up = f.result()
                results.append(plan_channel(ch, up, a.top, aa_by_core, a.mode))
            except SystemExit:
                errors.append(c.get("name"))
    results.sort(key=lambda p: p["id"])

    changed = [p for p in results if p["changed"]]
    if a.json:
        print(json.dumps({"top": [{"rank": m["rank"], "name": m["name"], "score": m["score"]} for m in top_models],
                          "channel_errors": errors,
                          "plan": [{k: v for k, v in p.items() if k not in ("raw", "mapping")} for p in results]},
                         ensure_ascii=False, indent=2))
    else:
        print(f"榜单前 {a.top}（全模型）: " + " / ".join(f'{m["name"]} {m["score"]}' for m in top_models))
        print(f"模式: {'渠道内取前 %d' % a.top if a.mode=='channel' else '全局前 %d 名' % a.top} | 启用渠道 {len(results)} 个，需要变动 {len(changed)} 个" + (f"，拉取失败 {errors}" if errors else ""))
        print("\n| 渠道 | 类型 | 改动 | 新增 | 摘除 | 备注 |")
        print("|---|---|---|---|---|---|")
        for p in results:
            note = p["fallback"] or ""
            print(f'| [{p["id"]}] {p["name"]} | {"FREE" if p["free"] else "普通"} | '
                  f'{len(p["before"])} → {len(p["after"])} | {", ".join(p["added"]) or "-"} | '
                  f'{", ".join(p["removed"]) or "-"} | {note} |')

    if a.apply and changed:
        ok, bad = [], []
        with cf.ThreadPoolExecutor(max_workers=min(a.concurrency, len(changed))) as ex:
            futs = {ex.submit(apply_plan, p): p for p in changed}
            for f in cf.as_completed(futs):
                p = futs[f]
                try:
                    f.result()
                    ok.append(p["name"])
                except SystemExit:
                    bad.append(p["name"])
        print(f"\n已应用 {len(ok)} 个渠道" + (f"，失败: {bad}" if bad else ""))

    print(f"\n耗时 {time.time() - t0:.1f}s" + ("（dry-run，未改任何配置）" if not a.apply else ""))


if __name__ == "__main__":
    main()
