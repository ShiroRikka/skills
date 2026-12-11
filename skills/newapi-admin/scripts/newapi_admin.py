#!/usr/bin/env python3
"""newapi_admin.py — New API (One API 系) 管理后台的命令行客户端。

凭据从环境变量读取（可放 /opt/data/.env）:
  NEWAPI_BASE_URL       站点地址, 如 https://aiapi.example.com
  NEWAPI_ACCESS_TOKEN   系统访问令牌 (个人设置→安全设置→系统访问令牌)
  NEWAPI_USER_ID        用户 ID, 站长通常是 1

用法:
  newapi_admin.py whoami                     # 验证凭据
  newapi_admin.py channels [关键词]           # 列渠道(可选按名称/模型过滤)
  newapi_admin.py channel <id>               # 看单个渠道详情(含模型列表)
  newapi_admin.py unbound                    # ★ 找出 /v1/models 有但没有启用渠道的模型 (400 元凶)
  newapi_admin.py test <channel_id> [model]  # 测试某渠道(可指定模型)
  newapi_admin.py test-model <model>         # 用某模型测试所有绑定它的渠道
  newapi_admin.py set-status <id> <1|2>      # 1=启用 2=手动禁用
  newapi_admin.py add-model <id> <模型...>    # 给渠道追加模型
  newapi_admin.py del-model <id> <模型...>    # 从渠道移除模型
  newapi_admin.py mapping <id>               # 查看渠道 model_mapping
  newapi_admin.py set-mapping <id> 别名=真实ID ...  # 新增/更新映射(别名=上游真实ID)
  newapi_admin.py del-mapping <id> 别名 ...   # 删除映射
  newapi_admin.py raw <method> <path> [json] # 兜底: 直接调任意管理接口
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("NEWAPI_BASE_URL", "").rstrip("/")
TOKEN = os.environ.get("NEWAPI_ACCESS_TOKEN", "")
UID = os.environ.get("NEWAPI_USER_ID", "1")


def die(msg: str, code: int = 1):
    print(f"❌ {msg}", file=sys.stderr)
    sys.exit(code)


def req(method: str, path: str, body=None, _retry_bearer=True):
    """调管理接口。系统访问令牌鉴权: Authorization 头 + New-Api-User 头。"""
    if not BASE or not TOKEN:
        die("缺少 NEWAPI_BASE_URL 或 NEWAPI_ACCESS_TOKEN 环境变量")
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Authorization", f"Bearer {TOKEN}" if _retry_bearer else TOKEN)
    r.add_header("New-Api-User", UID)
    r.add_header("Content-Type", "application/json")
    r.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            text = resp.read().decode()
    except urllib.error.HTTPError as e:
        # 401/403 时重试去掉 Bearer 前缀(不同版本鉴权头格式不同)
        if e.code in (401, 403) and _retry_bearer:
            return req(method, path, body, _retry_bearer=False)
        die(f"HTTP {e.code} {path}: {e.read().decode(errors='replace')[:300]}")
    except urllib.error.URLError as e:
        die(f"连接失败 {url}: {e.reason}")
    try:
        j = json.loads(text)
    except json.JSONDecodeError:
        return {"success": True, "data": text}
    if isinstance(j, dict) and j.get("success") is False:
        msg = j.get("message", "")
        # 无 Bearer 鉴权失败也重试一次
        if "无权" in msg or "登录" in msg or "unauthorized" in msg.lower():
            if _retry_bearer:
                return req(method, path, body, _retry_bearer=False)
        die(f"接口报错 {path}: {msg[:300]}")
    return j


def _get_channel(cid):
    ch = (req("GET", f"/api/channel/{cid}") or {}).get("data")
    if not ch:
        die(f"渠道 {cid} 不存在")
    return ch


def _split_models(raw):
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _parse_mapping(raw):
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def _put_channel(ch):
    """PUT 全量提交渠道；rc.49 不接受 status 字段。"""
    ch.pop("status", None)
    return req("PUT", "/api/channel/", ch)


def jprint(x):
    print(json.dumps(x, ensure_ascii=False, indent=2))


def all_channels():
    """翻页拉取全部渠道。rc.49 返回 {data:{items,page,total,...}}; 兼容旧的 data 为数组。"""
    out, page = [], 1
    while True:
        j = req("GET", f"/api/channel/?page={page}&page_size=100&id_sort=true")
        d = j.get("data") or {}
        items = d.get("items") if isinstance(d, dict) else d
        if not items:
            break
        out.extend(items)
        total = d.get("total") if isinstance(d, dict) else None
        if total is not None and len(out) >= total:
            break
        if len(items) < 100:
            break
        page += 1
    return out


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    cmd, args = sys.argv[1], sys.argv[2:]

    if cmd == "whoami":
        jprint(req("GET", "/api/user/self"))
    elif cmd == "channels":
        chs = all_channels()
        kw = args[0].lower() if args else ""
        for c in chs:
            models = (c.get("models") or "")
            blob = f'{c.get("name","")} {models} {c.get("base_url","")}'.lower()
            if kw and kw not in blob:
                continue
            st = {1: "✅启用", 2: "🚫手动禁用", 3: "⚠️自动禁用"}.get(c.get("status"), c.get("status"))
            print(f'[{c["id"]}] {st} {c.get("name")} | {c.get("type")} | {c.get("base_url")} | 模型{len(models.split(",")) if models else 0}个')
    elif cmd == "channel":
        jprint(req("GET", f"/api/channel/{args[0]}"))
    elif cmd == "unbound":
        # 菜单(/v1/models, 需 sk- 中转令牌) 与 实际启用渠道绑定模型的差集 = "has no provider supported" 的来源
        relay_key = os.environ.get("NEWAPI_RELAY_KEY") or os.environ.get("HERMES_CUSTOM_SRAPI_API_KEY")
        if not relay_key:
            die("缺中转令牌: 请设置 NEWAPI_RELAY_KEY 或 HERMES_CUSTOM_SRAPI_API_KEY")
        r = urllib.request.Request(f"{BASE}/v1/models")
        r.add_header("Authorization", f"Bearer {relay_key}")
        with urllib.request.urlopen(r, timeout=30) as resp:
            catalog = {m["id"] for m in json.loads(resp.read().decode()).get("data", [])}
        enabled_models = set()
        for c in all_channels():
            if c.get("status") == 1:
                enabled_models.update(x.strip() for x in (c.get("models") or "").split(",") if x.strip())
        missing = sorted(catalog - enabled_models)
        print(f"菜单挂了 {len(catalog)} 个模型, 启用渠道实际覆盖 {len(enabled_models)} 个, 缺口 {len(missing)} 个:")
        for m in missing:
            print(f"  ❌ {m}")
    elif cmd == "test":
        cid = args[0]
        model = f"?model={urllib.parse.quote(args[1])}" if len(args) > 1 else ""
        jprint(req("GET", f"/api/channel/test/{cid}{model}"))
    elif cmd == "test-model":
        jprint(req("GET", f"/api/channel/test?model={urllib.parse.quote(args[0])}"))
    elif cmd == "set-status":
        jprint(req("POST", f"/api/channel/{args[0]}/status", {"status": int(args[1])}))
    elif cmd in ("add-model", "del-model"):
        cid = args[0]
        ch = _get_channel(cid)
        cur = _split_models(ch.get("models"))
        mp = _parse_mapping(ch.get("model_mapping"))
        for m in args[1:]:
            if cmd == "add-model" and m not in cur:
                cur.append(m)
            if cmd == "del-model" and m in cur:
                cur.remove(m)
                mp.pop(m, None)  # 摘除别名时同步清理它的映射
        ch["models"] = ",".join(cur)
        ch["model_mapping"] = json.dumps(mp, ensure_ascii=False) if mp else ""
        jprint(_put_channel(ch))
        print(f"✅ {cmd}: 渠道 {cid} 现有 {len(cur)} 个模型, mapping {len(mp)} 条")
    elif cmd == "mapping":
        ch = _get_channel(args[0])
        print(json.dumps(_parse_mapping(ch.get("model_mapping")), ensure_ascii=False, indent=2))
    elif cmd == "set-mapping":
        cid = args[0]
        ch = _get_channel(cid)
        mp = _parse_mapping(ch.get("model_mapping"))
        for p in args[1:]:
            if "=" not in p:
                die(f"格式应为 别名=真实ID: {p}")
            a, b = p.split("=", 1)
            mp[a.strip()] = b.strip()
        ch["model_mapping"] = json.dumps(mp, ensure_ascii=False)
        jprint(_put_channel(ch))
        print(f"✅ set-mapping: 渠道 {cid} 现有 {len(mp)} 条映射")
    elif cmd == "del-mapping":
        cid = args[0]
        ch = _get_channel(cid)
        mp = _parse_mapping(ch.get("model_mapping"))
        for a in args[1:]:
            mp.pop(a.strip(), None)
        ch["model_mapping"] = json.dumps(mp, ensure_ascii=False) if mp else ""
        jprint(_put_channel(ch))
        print(f"✅ del-mapping: 渠道 {cid} 现有 {len(mp)} 条映射")
    elif cmd == "raw":
        method, path = args[0].upper(), args[1]
        body = json.loads(args[2]) if len(args) > 2 else None
        jprint(req(method, path, body))
    else:
        die(f"未知命令: {cmd}")


if __name__ == "__main__":
    main()
