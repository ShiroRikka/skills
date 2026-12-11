---
name: newapi-admin
description: New API（One API 系）中转站管理后台运维。用于 /newapi 按 Artificial Analysis 榜单批量调整渠道模型、排查渠道故障、管理 model_mapping、清理注册用户等站长操作。含管理 API 客户端脚本与已知坑清单。
license: MIT
metadata:
  version: 1.0.0
  updated: 2026-12-11
  tags: [newapi, one-api, relay, admin, channel]
---

# New API 管理后台（用户的 srapi 站）

触发词: 用户输入 /newapi 或'按榜单更新渠道(模型)'时, 直接执行下面的 SOP。

## ★ /newapi 按榜单更新 SOP
1. 拉上游: 对**全部启用渠道**逐个 GET /api/channel/fetch_models/{id}, 同时用 `channels` 与 `mapping <id>` 记录当前绑定和映射。
2. 拉榜单: `python3 skills/newapi-admin/scripts/aa_rank.py --top 20`（解析 AA 页面数据载荷里的精确 intelligenceIndex；**全模型，含闭源**；`--open-only` 只看开放权重）。失败时用 web_extract 同一 URL 兜底。
3. 对账（默认 `--mode cap`）: 全局统一挑选——所有启用渠道的「不同模型」加起来**不超过 `--cap`（默认 10）个**；同一模型在不同渠道/不同别名只算一个（主备线路）。选取顺序：先保底（每个渠道至少 1 个；上游对不上 AA 分数的渠道保留当前最强的 1 个），剩余名额按 AA 智能分从高到低分配。闭源/开放权重同等对待。
   - **显示名统一**: 每个模型在所有渠道用同一个规范 ID（AA 展示名去变体后缀、空格转连字符，如 `DeepSeek-V4.1-Flash-1017`、`Muse-Ember-1.1`），各渠道用它 + `model_mapping` 指向自己上游真实 ID。这样 `/v1/models` 菜单里每个模型只出现一次，主备线路自动 failover。
   - **:free 渠道**（上游列表里含任意 `:free` 结尾模型）: 只在 `:free` 模型里匹配, 非 `:free` 一律忽略不添加; 站点已绑定的非 `:free` 模型保留不动; 已绑定的 `:free` 模型仍按前五处理。
   - **保底规则**: 若该渠道上游候选（:free 渠道只看 :free）里没有任何一个进前五, 则不执行清空——保留（必要时添加）上游候选中 AA 智能分最高的一个, 其余非达标模型照常摘除; 对不上 AA 分数就保留当前已绑定的模型。
4. 应用: 直接跑 `python3 skills/newapi-admin/scripts/reconcile.py`（默认只出计划），确认后 `--apply` 一次执行：并发拉上游、算好目标模型、每渠道只发一次 PUT、自动清理被摘别名的 mapping。单渠道手工调整时才用 add-model/del-model/set-mapping。全程不测活。
5. 汇报: `reconcile.py` 已输出 Markdown 计划表，agent 只需补充榜单头部变化与异常说明。

## 管辖范围 (2026-12-11 用户变更, 必须遵守)
- 扫描与管理范围 = **全部已启用渠道**（含 7 openrouter / 8 kilo / 10 agnes），不再排除这三条。
- 榜单口径: AA **全模型**智能分（闭源/开放权重同等对待），够用即可，不追求开放权重。
- `:free` 规则: 以**上游 fetch_models 列表**判定；判定后只允许新增 `:free` 模型，具体见 SOP 第 3 步。
- 保底规则: 任何渠道都不允许被清空，见 SOP 第 3 步。
- 渠道优先级是用户按实际畅通程度手动排好的 (sensenova 150 > agnes 75 > modelscope 60 > AMD 40 > nvidia 30), 调整路由时尊重该顺序, 不要乱改 priority/weight。
- 名额规则: **全局去重上限 10 个模型**（`reconcile.py --cap` 可调）。同一模型的不同写法/不同渠道只算一个；每渠道至少保留 1 个；模型显示名跨渠道统一（靠 model_mapping 映射真实上游 ID）。参考分(2026-12-11): Kimi K3.1 Pro 46.6, Muse Ember 1.1 40.8, Step 5 40.4, DeepSeek V4.1 Flash 1017 32.4, Inkling 2 Small 30.7, MiniMax-M3.1-Flash 29.1, Qwen3.8-Flash-Next 28.5。
- 配置模型时默认**不做测活/端到端验证**: 拉上游列表→对照榜单挑选→add-model→直接汇报。慢思考模型会把测试拖到几分钟, 严重拖慢配置效率。只在用户明确要求验证、或排障 ('某个模型用不了') 时才动用 test 命令。
- 模型菜单项保留上游原名称; 上游真实 ID 与展示名不一致时用 model_mapping 别名（见 SOP 第 4 步）。手工别名（shirorikka/Auto→openrouter/free、kilo-auto/free）只要模型没被摘除就不动。

用户是站长, 自建 New API 网关 (srapi, 见 config.yaml 的 provider `srapi`)。用 skills/newapi-admin/scripts/newapi_admin.py 通过管理 REST API 操作, 不要让用户爬 Web 后台。

## 凭据
- 环境变量: NEWAPI_BASE_URL / NEWAPI_ACCESS_TOKEN / NEWAPI_USER_ID (通常 1)
- 令牌来源: 用户个人设置→安全设置→系统访问令牌, 用户自己放进 /opt/data/.env（先 `source /opt/data/.env`）
- 鉴权头: `Authorization` (Bearer 前缀与裸 token 两种格式脚本已自动重试) + `New-Api-User: <uid>` (必须, 缺了会 401)

## 常用命令
```bash
python3 skills/newapi-admin/scripts/newapi_admin.py whoami      # 验证凭据
... channels [关键词]   # 列渠道 (✅启用/🚫手动禁用/⚠️自动禁用)
... channel <id>        # 渠道详情
... unbound             # ★ /v1/models 菜单与启用渠道的差集 = 'has no provider supported' 400 的元凶
... test <id> [model]   # 测活单渠道
... test-model <model>  # 测所有绑定该模型的渠道
... set-status <id> <1|2>    # 启用/手动禁用
... add-model <id> <模型...> / del-model  # 改渠道模型列表 (先 GET 再 PUT 全量提交; del 会同步清理 mapping)
... mapping <id>              # 查看 model_mapping
... set-mapping <id> 别名=真实ID ...   # 新增/更新映射 (别名同时要进 models)
... del-mapping <id> 别名 ...         # 删除映射
python3 skills/newapi-admin/scripts/aa_rank.py --top 20   # AA 全模型智能分排名 (--open-only 只看开放权重)
python3 skills/newapi-admin/scripts/reconcile.py --apply      # 一键对账 (--cap 10 默认, --mode channel|global 旧策略)
... raw GET/POST/PUT /api/... [json]  # 兜底任意管理接口
```

## 已知坑 (rc.49 实测)
- 'has no provider supported' 通常是**上游透传错误** (如 ModelScope 对没 provider 的模型原样返回), 不一定是没绑渠道。用 `test <渠道id> <模型>` 定位是哪条渠道出的问题; `unbound` 只能查'菜单有但零渠道'的真正缺口。
- 渠道详情里的 `key` 是掩码, 拿不到明文, 别试图拿它直连上游。
- PUT /api/channel/ 请求体**不能含 status 字段** (源码 UpdateChannel 显式拒收 → 'Invalid parameters'); 改状态用专用接口 POST /api/channel/{id}/status {"status":1|2}。
- 渠道列表返回结构是 {data:{items,page,total}}, 不是数组; all_channels() 已兼容。
- GET /api/channel/test?model=x (批量测活) 是异步的, 返回 systask task_id, 结果轮询接口未定位; 单渠道 GET /api/channel/test/{id}?model= 是同步的, 直接给结果。
- /v1/models 是中转接口, 要 sk- 令牌 (HERMES_CUSTOM_SRAPI_API_KEY); 管理令牌打它会 401 'Invalid token'。
- 管理令牌是 scope 制: whoami 需要 profile:read scope; 渠道读写实测不需要额外 scope。
- 菜单(/v1/models)与渠道路由是两套: 模型挂菜单但没启用渠道绑定 → HTTP 400 'has no provider supported' (type: upstream_error), 重试无用。修复 = 绑到能出该模型的渠道, 或从菜单渠道移除该模型。
- 改渠道 = GET 单渠道 → 改字段 → 全量 PUT, 必须去掉 status。
- status 枚举: 1=启用, 2=手动禁用, 3=自动禁用。
- 上游账号问题的奇怪文案: 'For account security, please complete your profile via email verification' = 渠道上游账号没验证; 'rpm/tpm exhausted' = 上游限流; 都不是 New API 本身的错。
- model_mapping 可做大小写/别名兼容: 同一模型上游 ID 不同时, 渠道 models 列表收别名 + model_mapping {"别名":"真实ID"}。
- GitHub raw 被墙时用 api.github.com contents 接口 (Accept: application/vnd.github.raw) 拉源码。

## 敏感操作: 用户删除 (rc.49 安全验证流)
- DELETE /api/user/{id} 和 POST /api/user/manage 都要 X-Security-Proof 头 (SECURITY_PROOF_REQUIRED), 无验证直接删会 403。
- 流程: POST /api/verify {"method":"password","scope":"admin.user.delete","context":{"user_id":目标ID},"password":...} → 返回 data.proof_token (单次有效, 按目标用户绑定) → DELETE 时带 X-Security-Proof 头。
- 旧版(legacy)系统访问令牌无资格走验证 (ACCESS_TOKEN_LEGACY_RETIRED), 需要在安全设置创建新令牌; 站长密码放 /opt/data/.env 的 NEWAPI_ADMIN_PASSWORD (不经过聊天)。
- /api/verify 有临界速率限制: 连续验证会 429, 批量删除时每删一个隔 10-15s, 429 后等 30-45s 再试。
- 2026-11-10 已清完全部 22 个注册用户 + 事后新增的爬虫号 (id=57), 仅剩 id=1 ShiroRikka (root); 注册入口已关闭 (RegisterEnabled=false, 公开 /api/status 可验)。站点定位是纯私人中转; 用户要拉人时用管理员接口建号或临时开注册。

- 2026-12-11: PUT /api/channel/ 请求体**必须去掉 status**; add-model/del-model 已统一走 `_put_channel`, 漏 pop 会返回 'Invalid parameters'。
- 2026-12-11: `del-model` 会同步清理该别名的 model_mapping, 避免悬空映射; set-mapping 在渠道映射为空时写入空串。
- 2026-12-11: `:free` 渠道以**上游** fetch_models 判定, 不看当前绑定; 保底规则用于避免榜单前五全不匹配时把渠道清空。

- 2026-12-11: AA 页面表格分数是取整且混入闭源；**别用表格 + 家族名单猜开放权重**，直接解析页面 RSC 载荷的 `isOpenWeights` / `intelligenceIndex`（`aa_rank.py` 已实现）。
- 2026-12-11: 新增 `scripts/reconcile.py` 一条命令完成对账（并发拉上游 + 榜单 + 目标模型 + 单次 PUT），默认 dry-run。

- 2026-12-11: 模型去重按「匹配到的 AA 模型核心」算，不是按绑定名；否则同一模型的不同写法（带/不带版本号、带前缀）会被当成多个。
- 2026-12-11: 全局上限模式为默认（`--mode cap --cap 10`），保证 `/v1/models` 菜单不臃肿。

- 2026-12-11: 显示名统一后，`models` 里放规范名、`model_mapping` 放 规范名→上游真实ID；不要往 models 里塞上游原始 ID，否则菜单会重复。
- 2026-12-11: 判断 free 渠道的「手工别名」要看 mapping 解析后的真实 ID（Auto→xxx:free 算 free 模型，不能再当手动模型保底）。

## 官方动态
官方 Skills 插件: QuantumNous/skills。`newapi`(用户级, 查模型/令牌/余额) 已发布; `newapi-admin`(管理员级) 2026-11 仍是'敬请期待'。本 skill 是其替代品。
