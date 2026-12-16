# roles

角色作者使用的结构化规格目录。

- `role_NNN_*.json`：已接入角色的正式规格（`schema_version=2`），`role audit --all` 会逐个对照源码审计。
- `role_dsl.example.json`：一句话角色 DSL 示例（索引 999，仅作模板，不对应真实角色）。

规格统一字段（除 DSL 必填项外）：

- `name_en`：英文名，与 wiki 角色页一致；玩家自定义角色可为 `null`。
- `script`：角色当前所在的固定剧本名数组（由 `g_boardRole` 实际登记生成，可为空数组）。
- `collection`：所属自制合集（如「华灯初上」「山雨欲来」），没有则 `null`。
- `ability_categories`：wiki「角色能力类型」标签，取值见 `docs/wiki/BOTC角色能力类别索引.md`。
- `detail_page`：是否已有角色详情页分段；`false` 时审计把缺失的 `g_tipRoleAt/g_tipRoleN` 降级为警告。

推荐流程：

```powershell
tools\botc.cmd design prompt "一句话角色能力"
tools\botc.cmd design validate roles\角色规格.json
tools\botc.cmd design compile roles\角色规格.json --out roles\角色计划.md
tools\botc.cmd role audit --all
tools\botc.cmd role index --check
```

详细格式见 [`docs/ROLE_DSL.md`](../docs/ROLE_DSL.md)。
