#!/usr/bin/env python3
"""reconcile.py — 按 Artificial Analysis 智能分对账 New API 渠道模型。

一条命令完成：并发拉上游 → 榜单打分 → 全局去重挑选 → 输出计划（默认只读）/ 执行。

用法:
  python3 reconcile.py                 # 只出计划（dry-run）
  python3 reconcile.py --apply         # 执行（每渠道一次 PUT）
  python3 reconcile.py --json          # 机器可读计划
  python3 reconcile.py --cap 10        # 全局去重模型上限（默认 10）
  python3 reconcile.py --mode channel  # 旧策略：每渠道取前 N（--top）
  python3 reconcile.py --mode global   # 旧策略：全局前 N 名次

规则:
  - 榜单：AA 全模型精确智能分（闭源/开放同等对待）
  - 全局去重上限 cap：所有启用渠道的「不同模型」加起来不超过 cap 个，
    同一模型绑在多个渠道只算一个（主备线路）
  - 每个启用渠道至少保留 1 个模型；上游模型都对不上 AA 分数时保留它当前最强的 1 个
  - :free 渠道：上游含 :free 模型则只挑 :free 模型；已绑定的非 :free 模型（如 Auto）保留
  - 已有 model_mapping 一律保留；摘除别名时自动清理映射
"""
import argparse
import concurrent.futures as cf
import re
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
    cid = c["id"]
    ch = req("GET", f"/api/channel/{cid}")["data"]
    up = req("GET", f"/api/channel/fetch_models/{cid}").get("data") or []
    if isinstance(up, dict):
        up = list(up.values())
    return cid, ch, [str(x) for x in up]


def make_lookup(aa_by_core):
    """精确 core 匹配；允许版本号后缀差异（cand 核心 + 纯数字 → AA 核心）。"""
    keys = list(aa_by_core)

    def lookup(k):
        info = aa_by_core.get(k)
        if info:
            return info
        for ak in keys:
            if ak.startswith(k) and ak[len(k):].isdigit():
                return aa_by_core[ak]
            if k.startswith(ak) and k[len(ak):].isdigit():
                return aa_by_core[ak]
        return None

    return lookup


def slug_name(aa_name):
    """AA 展示名 → 规范模型 ID（跨渠道统一）。"""
    n = re.sub(r"\s*\([^)]*\)", "", aa_name)          # 去掉 (Max)/(Xhigh) 等变体后缀
    n = re.sub(r",\s*Default Fallback", "", n)
    n = n.replace(" ", "-")
    n = re.sub(r"[^0-9A-Za-z._:-]", "", n)
    return n


def make_canon(lookup):
    def canon(x):
        info = lookup(core(x))
        return info["core"] if info else core(x)
    return canon


def prepare(ch, upstream):
    bound = split(ch.get("models"))
    mapping = parse_mapping(ch.get("model_mapping"))
    free_ch = any(u.endswith(":free") for u in upstream)
    cand = [u for u in upstream if (not free_ch or u.endswith(":free"))]
    real = lambda b: mapping.get(b, b)  # noqa: E731
    is_free_binding = lambda b: real(b).endswith(":free")  # noqa: E731
    return {
        "id": ch["id"], "name": ch["name"], "raw": ch, "bound": bound,
        "mapping": mapping, "free": free_ch, "cand": cand, "upstream": len(upstream),
        "real": real, "is_free_binding": is_free_binding,
    }


def select_cap(chans, aa_by_core, cap):
    """全局去重选取：先保底（每渠道至少 1 个），再按 AA 分数补满 cap。

    去重的键是「匹配到的 AA 模型核心」，因此同一模型的不同别名/不同渠道写法只算一个。
    """
    lookup = make_lookup(aa_by_core)
    canon = make_canon(lookup)
    mandatory = {}  # canon -> 展示名
    forced = set()

    # 1) 必保：无分数渠道保留当前 1 个；free 渠道已绑定的非 free 模型保留
    for c in chans:
        if c["free"]:
            for b in c["bound"]:
                if not c["is_free_binding"](b):  # 映射后仍不是 :free 的才算手工别名
                    mandatory.setdefault(canon(b), b)
        scored = [x for x in c["cand"] if lookup(core(x))]
        if not scored:
            keep = c["bound"][0] if c["bound"] else (c["cand"][0] if c["cand"] else None)
            if keep:
                mandatory.setdefault(canon(keep), keep)
                forced.add(c["id"])

    # 2) 全局候选按分数排序（以 AA 核心去重）
    ranked, seen = [], set()
    for c in chans:
        for x in c["cand"]:
            info = lookup(core(x))
            if not info:
                continue
            k = info["core"]
            if k in seen or k in mandatory:
                continue
            seen.add(k)
            ranked.append((info["score"], k, x))
    ranked.sort(key=lambda t: -t[0])

    slots = max(0, cap - len(mandatory))
    picked = [k for _, k, _ in ranked[:slots] if k not in mandatory]

    # 3) 覆盖率兜底：有分数但一个都没选上的渠道，补它自己的最高分模型
    def served(c, keys):
        return [x for x in c["cand"] if canon(x) in keys]

    for c in chans:
        if c["id"] in forced or served(c, picked):
            continue
        scored = [(lookup(core(x))["score"], x) for x in c["cand"] if lookup(core(x))]
        if not scored:
            continue
        k = canon(max(scored)[1])
        if k not in picked:
            picked.append(k)
            while len(mandatory) + len(picked) > cap:
                for drop in sorted(picked, key=lambda kk: lookup(kk)["score"] if kk in aa_by_core else 0):
                    users = [cc for cc in chans if served(cc, {drop})]
                    keepable = all(served(cc, set(picked) - {drop}) for cc in users)
                    if drop != k and keepable:
                        picked.remove(drop)
                        break
                else:
                    break
    display = {k: slug_name(aa_by_core[k]["name"]) for k in picked if k in aa_by_core}
    for k, v in mandatory.items():
        display.setdefault(k, v)
    return mandatory, picked, lookup, canon, display


def plan_channel(c, selected, lookup, canon, display):
    names, newmap = [], {}
    for k in selected:
        dname = display.get(k, k)
        hit = next((b for b in c["bound"] if canon(b) == k), None)
        if hit is not None:
            real = c["mapping"].get(hit, hit)
        else:
            up = next((x for x in c["cand"] if canon(x) == k), None)
            if up is None:
                continue
            real = up
        names.append(dname)
        if real != dname:
            newmap[dname] = real

    # free 渠道：已绑定的非 :free 手工别名（Auto 等）原样保留
    if c["free"]:
        for b in c["bound"]:
            if not b.endswith(":free") and b not in names:
                names.insert(0, b)
                if b in c["mapping"]:
                    newmap[b] = c["mapping"][b]

    names = list(dict.fromkeys(names))
    if not names:
        names = list(c["bound"])
        newmap = {k: v for k, v in c["mapping"].items() if k in names}
    removed = [b for b in c["bound"] if b not in names]
    return {
        "id": c["id"], "name": c["name"], "free": c["free"],
        "before": c["bound"], "after": names,
        "added": [x for x in names if x not in c["bound"]],
        "removed": removed, "changed": names != c["bound"] or newmap != c["mapping"],
        "mapping": c["mapping"], "new_mapping": newmap, "raw": c["raw"],
    }


def apply_plan(p):
    ch = dict(p["raw"])
    mp = dict(p.get("new_mapping") or {})
    ch["models"] = ",".join(p["after"])
    ch["model_mapping"] = json.dumps(mp, ensure_ascii=False) if mp else ""
    ch.pop("status", None)
    req("PUT", "/api/channel/", ch)
    return p["id"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--mode", choices=["cap", "channel", "global"], default="cap")
    ap.add_argument("--cap", type=int, default=10)
    ap.add_argument("--top", type=int, default=5, help="channel/global 模式下每渠道/全局前 N")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    t0 = time.time()

    aa = aa_fetch(refresh=a.refresh)
    aa_by_core = {m["core"]: m for m in aa}
    lookup = make_lookup(aa_by_core)

    chs = [c for c in all_channels() if c.get("status") == 1]
    if not chs:
        die("没有启用的渠道")

    chans, errors = [], []
    with cf.ThreadPoolExecutor(max_workers=a.concurrency) as ex:
        futs = {ex.submit(pull_channel, c): c for c in chs}
        for f in cf.as_completed(futs):
            c = futs[f]
            try:
                cid, ch, up = f.result()
                chans.append(prepare(ch, up))
            except SystemExit:
                errors.append(c.get("name"))
    chans.sort(key=lambda c: c["id"])

    canon = make_canon(lookup)
    if a.mode == "cap":
        mandatory, picked, lookup, canon, display = select_cap(chans, aa_by_core, a.cap)
        selected = list(mandatory) + picked
        plans = [plan_channel(c, selected, lookup, canon, display) for c in chans]
    elif a.mode == "channel":
        selected = []
        plans = []
        for c in chans:
            scored = sorted(
                ((lookup(core(x))["score"], x) for x in c["cand"] if lookup(core(x))),
                key=lambda t: -t[0],
            )
            pick, seen = [], set()
            for _, x in scored:
                if core(x) in seen:
                    continue
                seen.add(core(x))
                pick.append(core(x))
                if len(pick) >= a.top:
                    break
            plans.append(plan_channel(c, pick, lookup, canon, {k: k for k in pick}))
        distinct = sorted({core(c["real"](m)) for c in chans for m in c["bound"]})
    else:
        top = [m["core"] for m in aa if m["rank"] <= a.top]
        plans = []
        for c in chans:
            pick = [core(x) for x in c["cand"] if core(x) in top]
            pick = list(dict.fromkeys(pick))
            plans.append(plan_channel(c, pick, lookup, canon, {k: k for k in pick}))
        distinct = sorted({core(c["real"](m)) for c in chans for m in c["bound"]})

    changed = [p for p in plans if p["changed"]]
    menu_names = sorted({m for p in plans for m in p["after"]})

    if a.json:
        print(json.dumps({
            "mode": a.mode, "cap": a.cap, "channel_errors": errors,
            "distinct_before": len({canon(m) for c in chans for m in c["bound"]}),
            "distinct_after": len(menu_names),
            "plan": [{k: v for k, v in p.items() if k not in ("raw", "mapping")} for p in plans],
        }, ensure_ascii=False, indent=2))
    else:
        mode_label = {"cap": f"全局去重上限 {a.cap}", "channel": f"每渠道前 {a.top}", "global": f"全局前 {a.top} 名次"}[a.mode]
        print(f"模式: {mode_label} | 启用渠道 {len(plans)} 个，需要变动 {len(changed)} 个"
              + (f"，拉取失败 {errors}" if errors else ""))
        print(f"菜单模型数: {len({m for c in chans for m in c['bound']})} → {len(menu_names)}（跨渠道同名只算一个）")
        print("\n| 渠道 | 类型 | 改动 | 新增 | 摘除 |")
        print("|---|---|---|---|---|")
        for p in plans:
            print(f'| [{p["id"]}] {p["name"]} | {"FREE" if p["free"] else "普通"} | '
                  f'{len(p["before"])} → {len(p["after"])} | {", ".join(p["added"]) or "-"} | '
                  f'{", ".join(p["removed"]) or "-"} |')
        if a.mode == "cap":
            print("\n最终菜单模型（跨渠道统一显示名）:")
            route = {}
            for p in plans:
                for m in p["after"]:
                    route.setdefault(m, []).append(p["name"])
            for m in sorted(route):
                print(f"  - {m}  ← {', '.join(route[m])}")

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
        if bad:
            sys.exit(2)

    tail = f"\n耗时 {time.time() - t0:.1f}s" + ("（dry-run，未改任何配置）" if not a.apply else "")
    print(tail, file=sys.stderr if a.json else sys.stdout)


if __name__ == "__main__":
    main()
