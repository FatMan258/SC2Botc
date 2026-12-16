---
name: botc-role-change
description: BOTC 新角色接入、身份变化、能力来源与 token 生命周期流程。用于角色表、板子归属、夜序、相克、角色 DSL 和 role audit。
---

# BOTC 角色实现与身份变化

角色索引只是入口，完整实现还包括数据表、能力层、token、夜序、板子、文案和测试。先维护可审计规格，再做最小代码接入。

## 何时加载

- 新增、替换或调整角色，修改角色索引、阵营、目标类型或行动类型。
- 修改哲学家、食人族、炼金术士、科学怪人、说书人赋予等能力来源。
- 修改理发师、麻脸巫婆、方古、画皮、入殓师等身份或阵营变化。
- 新增 token、死亡 token、角色详情、夜序位置、相克文本或角色筛选分类。
- 运行或修复 `role audit`、角色 DSL 校验和角色接入清单。

## 先读与定位

先读 [AGENTS.md](../../../AGENTS.md)、`docs/agents/roles.md` 和 `docs/agents/role-index.md`，以及 [ROLE_DSL.md](../../../docs/ROLE_DSL.md)。

角色规格位于 `roles/role_NNN_*.json`，参考同阵营、同行动类型的现有规格和 `roles/README.md`。不要凭空创造字段；以 `tools/role_design.py` 的 schema 与 `tools/role_workflow.py` 的审计逻辑为准。

```powershell
tools/botc.cmd role list
tools/botc.cmd design validate roles\role_NNN_xxx.json
tools/botc.cmd role audit roles\role_NNN_xxx.json
rg -n -F -m 20 'g_roleName[NNN]' scripts\BOTC.galaxy
rg -n -F -m 20 'BOTC_SetSeatRole' scripts\BOTC.galaxy
```

若 `work/code_index.md` 已生成，可先用它定位角色专属函数；否则按角色名、索引和已有函数名精确搜索。禁止整份读取主脚本。

## 角色规格与 DSL

- DSL 使用 `schema_version=2`；自然语言不明确时保留 TODO 并向用户确认。
- 不得自行补出时机、目标数量、存活限制、持续时间、次数、胜负条件或隐藏副作用。
- 复合能力拆成多个具体效果，分别记录对象、时机、持续时间、结算入口和失效方式。
- `night_order` 分 `rules`、`role_change`、`interference`、`kill`、`information`、`utility`。
- 未确认具体行号时使用同类 `anchor_role` 与 `relation=before/after/near`，不要猜行号。
- 首夜和次夜起顺序分别填写；不行动的一侧为空；触发型能力不硬塞进普通夜序。
- `tokens` 必须写清 id、名称、短名、作用、放置者、时机、移除、可见性、图标和清理。
- `jinxes` 记录相克对象和结算差异；`tests` 是验收内容，不是可选说明。
- `implementation.required_functions` 与 `required_symbols` 应和真实代码一致。

## 索引与数据表不变量

- 角色 ID 区间：内置 0–300、玩家自定义 301–500、原创 DLC 501–1000；当前已定义到 178。角色索引数组统一长度 1001（`g_cAdjTeam` / `g_cAdjDelta` 6006、`g_cForce` 8008），已停用的旧夜序表与 `g_roleKey` 仍是 176；新增索引必须按实际表长和对应循环扩容。
- Rs 普通角色由 `BOTC_RsStandardRole()` 判定为 `0..172 + 174`；173 和 175 以上不因此进入普通 Rs，全员追忆也仍排除 174。
- 新角色至少检查 `g_roleName`、`g_roleTeam`、`g_roleAlign`、`g_roleTag`。
- 新镇民还必须检查 `g_roleInfoClass`，它影响随机配板、持续信息保底和不在场身份抽取。
- 检查 `g_roleTargets`、`g_roleAct`、`g_noAllFirst`、`g_noAllOther` 与 `g_roleKey`。
- 接入能力总表、详情页、关键词、身份图、夜序图和相克说明；长静态文本使用 `string[]` 常量。
- 角色规格中的阵营和对齐值必须与审计器接受的枚举一致。
- 角色是否在当前板子使用 `BOTC_BoardHasRole()` 或 `BOTC_RoleOnBoard()`；是否实际在场不能用板子池代替。
- 自定义板 7 的 `g_boardRole[7]`、`g_boardRoleN[7]` 与【赋予能力】必须同步。
- 每条板子角色容量为 256，`g_boardRole` 总长 38656（151 个板号，直接按板号索引），不得越界或覆盖相邻板子；单个数组声明必须 < 65536。
- 143..146 是全员追忆占位身份，不进入普通角色池；实验和自定义角色按 AGENTS 规则入池。

## 能力来源与身份变化

- 被动、触发、信息和胜利效果必须经过 `BOTC_HasAbility()`、`BOTC_AbilityWorks()` 等能力层。
- `BOTC_HasAbility()` 只回答是否拥有；是否生效、来源座位和是否在场分别调用对应函数。
- 多人持有、借用、复制和赋予时，必须区分“能力属于谁”“谁发动”“效果落在谁身上”。
- 身份变化统一调用 `BOTC_SetSeatRole()`，并检查 `BOTC_ChangeRoleMsg()` 的告知口径。
- 全员追忆中使用 `BOTC_TransitionRoleName()` 判断是否带阵营前缀，并遵守 `g_guessRoleDone` 解锁规则。
- 认知覆盖通过 `BOTC_BelievedRole()` 等表面身份层处理，不能覆盖说书人真值行。
- 其他角色改身份不得误清 `g_philoRole`；旧身份的限制 token 必须按规则清除。
- 来源离场调用 `BOTC_SourceGoneCleanup()`，但毒、醉酒等持续效果存在例外，逐项核对。
- 公开声称统一走 `BOTC_DeclareOpen()`、`BOTC_DeclareRender()`、`BOTC_DeclareClick()`，不能新增身份专属可见入口。

## Token 与死亡登记

- 新 token 同步 `g_tokName`、`g_tokShort`、`g_tokIcon`、`g_tokRole`。
- 每个 token 都要覆盖放置、重复放置、移除、跨日、死亡、换位、来源离场、第二局和全部观察者行。
- 隐藏 token 使用现有 `BOTC_TokHidden()` / `BOTC_IsHiddenTok()` 口径，不另造可见性标记。
- 新死亡类型同步 `g_deathTok`、`g_deathKind`、`g_deathByDemon`、`g_deathImp` 和 `g_deathN`。
- 专属死亡 token 还需接入 `g_roleDeathTok`，并验证公开死亡文本不泄露来源。

## 实施顺序

1. 确认索引、名称、阵营、目标、次数、时机、持续时间和夜序；缺信息先提问。
2. 新建或更新角色规格，运行 `design validate`，必要时用 `design compile` 生成接入计划。
3. 按审计器要求接入角色标量、文本、资源和板子归属。
4. 实现主动面板或触发效果，并接入能力来源、目标校验、结算和失效路径。
5. 接入 token、死亡类型、相克、身份变化、全员追忆和自定义池。
6. 运行 `role audit roles\role_NNN_xxx.json`，逐项处理 error；warning 要确认是否符合预期。
7. 运行 `tools/botc.cmd check`；默认不自动构建，用户明确要求构建或发布时再运行 `build` 和 `inspect`。
8. 按规格 `tests` 做代码级和实测清单核对；不自动启动游戏。

## 常见回归

- 只加 `g_roleName` 和技能按钮，漏阵营、目标、夜序、信息分类、板子或资源。
- 新角色在自定义板上，但【赋予能力】仍读旧缓存；需检查 `BOTC_CustomSyncBoardRoles()`。
- 后定义的 `BOTC_CustomRoleVisible()` 缺少前置原型，导致整个自定义脚本编译失败。
- 用 `BOTC_RoleOnBoard()` 判断角色在场，把可选池误当成实际在场。
- 只按原生角色索引结算，导致借用、复制、赋予或中毒醉酒路径错误。
- 身份转变后旧 token、旧夜序、旧技能按钮或旧认知覆盖仍残留。
- token 只写说书人一行，或重开时只清当前观察者，造成玩家视野残留。
- 为“修复”一个相克而改变通用结算顺序，影响其他角色和黎明公开顺序。
- 限次角色选否后消耗次数，或触发型角色被错误加入普通唤醒链。

## 角色实现的证据要求

- 给出角色索引、JSON 路径、规格校验结果和实际修改的函数。
- 列出接入的数据表、板子、夜序、token、资源、文案和相克条目。
- 对能力来源说明原生、借用、复制、赋予和嵌套获得时分别走哪个函数。
- 对身份变化说明旧身份限制、认知覆盖、告知文本和来源清理如何处理。
- 对主动技能说明目标校验、确认、取消、收回、限次和中毒醉酒分支。
- 对死亡或信息能力说明触发时机、读取的是真值还是登记值、公开还是私聊。
- 对自定义池说明 `g_boardRole[7]`、`g_boardRoleN[7]` 与赋予窗口是否同步。
- 对无法从规格确定的规则保留 TODO，不以“通常如此”代替用户确认。

## 身份变化核对矩阵

- 镇民变为外来者、爪牙或恶魔时，阵营胜利条件和信息分类是否更新。
- 恶魔变为其他身份时，旧恶魔 token、夜序和胜利检测是否清理。
- 外来者变为镇民时，配板数量是否只影响开局而不重复改写。
- 借用能力者改变真实身份后，来源记录和旧能力限制是否按规则保留或移除。
- 来源角色死亡、离场、换身份和被复活后，目标能力是否重新计算。
- 玩家认知被改变时，自己看到的角色、私聊告知和公开声称是否分离。
- 全员追忆猜测前后，角色详情、技能按钮和真值魔典是否一致。
- 第二局重新发牌时，`g_philoRole`、复制来源和赋予能力缓存是否重置。

## 停止并询问的条件

- 规则未说明目标数量、存活限制、失效时机或持续时间。
- 官方相克与当前通用能力层冲突，无法判断谁优先。
- 新角色需要修改通用死亡、胜利或座位模型才能实现。
- 规格索引与现有脚本、角色列表或审计器结果不一致。
- 需要新增未确认资源、外部依赖或大规模扩容。
- 修改会波及多个无关角色或要求重排整个角色表。
