# newapi-admin 执行手册

> 本文件是 `SKILL.md` 的补充：执行顺序、判定细节与红线。按需加载。

## 环境

```bash
cd skills/newapi-admin
set -a; . ./.env; set +a        # NEWAPI_BASE_URL / NEWAPI_ACCESS_TOKEN / NEWAPI_USER_ID
python3 scripts/newapi_admin.py whoami
```

- 脚本只用 Python 标准库，无需安装依赖。
- 凭据文件权限 600，**不要打印 token 明文**。

## 判定规则

1. **扫描/管理范围 = 全部已启用渠道**（`status=1`，含 openrouter/kilo/agnes）。
2. **排名口径**：AA 全模型智能分（闭源/开放权重都算）。**全局去重上限默认 10 个模型**（`--cap`）；模型显示名跨渠道统一（`models` 放规范名 + `model_mapping` 映射真实上游 ID），保证 `/v1/models` 菜单不重复：所有启用渠道的不同模型加起来不超过 10 个，同一模型多渠道路由/多种写法只算一个，每个渠道至少 1 个；`--mode channel|global` 可切回按渠道取前 N / 全局前 N 名次的旧策略。
3. **`:free` 渠道**：以上游 `fetch_models` 列表判定。上游含任意 `:free` 结尾模型 →
   该渠道只能新增 `:free` 模型；非 `:free` 一律忽略不添加；已绑定的非 `:free` 模型保留不动；
   已绑定的 `:free` 模型仍按榜单前五处理。
4. **保底规则**：若渠道上游候选（`:free` 渠道只看 `:free`）里没有任何一个能对上 AA 分数，
   则保持现状不动（不清空渠道）。
5. **model_mapping**：脚本会按规范名重建映射（规范名 → 上游真实 ID）；手工别名（Auto→openrouter/free）保留；上游真实 ID 与绑定名不一致（大小写/前缀/版本后缀）时，
   用别名进 `models` + `set-mapping <id> 别名=真实ID`；`del-model` 会自动清理对应映射；
   手工别名（如 Auto→openrouter/free）只要模型没被摘除就不动。

## 一键执行

```bash
python3 scripts/reconcile.py            # 只出计划
python3 scripts/reconcile.py --apply    # 执行（每渠道一次 PUT）
python3 scripts/reconcile.py --json     # 机器可读
python3 scripts/reconcile.py --cap 10   # 调整全局模型上限
python3 scripts/reconcile.py --mode channel --top 5  # 旧策略：每渠道前 5
```

## 应用步骤

- 增删模型后 PUT 必须 **GET 全量 → 去掉 `status` → PUT**（脚本 `_put_channel` 已处理）
- 单渠道失败记录后继续，不阻塞其它渠道
- 改完复核：每渠道至少 1 个模型；映射无悬空条目

## 红线

- 不改 `priority` / `weight`（用户按畅通程度手动排好）
- 不做测活/端到端验证（慢思考模型会拖几分钟），除非用户明确要求或排障
- 不改渠道启用状态、不动用户/令牌/注册开关（除非用户明确要求）
