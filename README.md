# ShiroRikka / skills

个人常用 **Agent Skills** 合集，遵循 [Agent Skills](https://agentskills.io) 通用规范：
每个技能一个目录，`SKILL.md` 带 YAML frontmatter，脚本/参考资料分目录存放。
Claude Code、DSH、以及其它支持该规范的 agent 可直接加载。

## 技能列表

| 技能 | 用途 | 依赖 |
|---|---|---|
| [`newapi-admin`](skills/newapi-admin/) | New API 中转站管理后台：按 Artificial Analysis 榜单批量调整渠道模型（`reconcile.py` 一条命令 dry-run / apply，全局去重默认限 10 个模型）、渠道排障、model_mapping、用户管理 | Python 3（仅标准库） |

## 目录结构

```
skills/
└── newapi-admin/
    ├── SKILL.md              # 必需：frontmatter + 触发条件 + SOP
    ├── scripts/              # 可选：可执行脚本
    │   ├── newapi_admin.py   # 管理 API 客户端
    │   ├── aa_rank.py        # AA 榜单抓取与智能分排名
    │   └── reconcile.py      # 一键对账：并发拉上游 → 算目标模型 → dry-run/apply
    └── references/           # 可选：按需加载的长文档
        └── ops-playbook.md   # 执行手册 / 红线
```

## 使用方式

把技能目录拷到 agent 的 skills 目录即可（不同运行时路径不同）：

```bash
git clone https://github.com/ShiroRikka/skills.git
cp -r skills/newapi-admin ~/.claude/skills/     # Claude Code
cp -r skills/newapi-admin ~/.dsh/skills/        # DSH
```

凭据不随仓库分发：按各技能 `SKILL.md` 的「凭据」一节放到本地 `.env`（不要在聊天或提交里出现）。

## 新增技能规范

1. 目录名 = 技能名：小写字母、数字、连字符，不超过 64 字符，如 `newapi-admin`
2. `SKILL.md` frontmatter 至少包含：

   ```yaml
   ---
   name: 技能名（与目录同名）
   description: 一句话说明「做什么 + 什么时候用」，不超过 1024 字符
   license: MIT
   metadata:
     version: 1.0.0
     updated: YYYY-MM-DD
   ---
   ```

3. 正文只写 agent 执行所需内容：触发条件 → SOP → 命令 → 红线/已知坑
4. 脚本放 `scripts/`（保证无第三方依赖优先）、长文档放 `references/`、素材放 `assets/`
5. 禁止提交任何密钥、token、密码、真实姓名等敏感信息

## License

[MIT](LICENSE) © ShiroRikka
