---
name: botc-build-release
description: BOTC 检查、构建、地图 inspect 与发布收尾流程。用于分离脚本、依赖、素材、日志核验，以及 CHANGELOG 和腾讯文档边界判断。
---

# BOTC 构建、检查与发布边界

默认交付到静态检查、构建和地图 inspect，不自行启动游戏。发布、实测、 changelog 和远端文档同步必须按任务范围与授权执行。

## 何时加载

- 完成 Galaxy、角色数据、工具测试或 UI 资源修改后准备验证。
- `check`、`build`、`inspect` 失败，需要区分源码错误、格式问题和打包问题。
- 修改分离脚本注入、`MapScript.galaxy`、依赖、私有包或运行素材。
- 用户要求发布、release/test 私有模式、日志分析或最终交付核验。
- 判断是否需要更新 CHANGELOG、同步腾讯文档、提交或更新项目记忆。

## 先读与定位

先读 [AGENTS.md](../../../AGENTS.md) 和 `docs/agents/workflow.md`。构建参数以 `tools/botc.py` 和 `tools/botc_config.py` 的实际实现为准，不猜环境变量或输出文件名。

```powershell
tools/botc.cmd check
tools/botc.cmd check --fast
tools/botc.cmd build
tools/botc.cmd inspect
py -3 -m unittest discover -s tools\tests -v
```

`check` 包含 galaxy-checker 以及 BOM、CRLF、板子容量、回调签名和空格补齐等项目规则。`--fast` 只用于快速回归，交付前仍应运行完整检查。

## 标准闭环

1. 确认改动范围只覆盖本次功能或缺陷，没有整份格式化、重排或无关重命名。
2. 精确搜索命中函数和字符串，只读取必要代码；禁止整份读取约 11 万行的 `scripts/BOTC.galaxy`。
3. 修改 Galaxy 后运行 `tools/botc.cmd check`；首个 error 先读完整上下文，不盲目批量修。
4. 涉及角色规格、索引、夜序、token 或相克时运行对应 `role audit`。
5. 涉及工具、DSL、配板或索引生成时运行 Python 单元测试；修改 `.agents/skills/botc-*` 或 `.github/agents/botc-*` 后运行 `py -3 tools/botc.py agents lint`。
6. 运行 `tools/botc.cmd build`，保留完整输出；失败时区分源码检查、MPQ 写入和依赖问题。
7. 对本次输出地图运行 `tools/botc.cmd inspect "构建出的地图.SC2Map"`；不带路径时确认它检查的是最新构建。
8. 核对地图脚本、自定义区段、初始化函数、依赖、UI 和资源，以及 inspect 末尾整图 check。
9. 让匹配的项目审查 agent 复核差异和工具结果；只处理本次范围内且能证实的问题。
10. 最终报告列出实际运行的命令、结果、构建路径和未验证项，不把构建成功说成画面验收。

## 分离脚本边界

- 正式源文件是 `scripts/BOTC.galaxy`，当前约 7 MB，不拆成 MapInit、Config、UI 等多文件。
- 默认构建是分离脚本模式；源文件作为包内 `BOTC_CustomLogic.galaxy` 成员注入或挂载。
- `MapScript.galaxy` 只替换 `// Custom Script: BOTC_Init()` 与 `// Custom Script Initialization` 之间的区段。
- 保留编辑器生成的文件头尾、触发器初始化、`InitCustomScript()` 和 `InitMap()`。
- 不得把整个 `MapScript.galaxy` 替换成 `BOTC.galaxy`，也不要改回内联模式。
- 写入后回读确认自定义脚本首尾标记、初始化函数和 `InitMap()` 均存在。
- 基础地图 `base/BOTC.map` 不被原地修改；每次构建生成新的输出地图。
- 只有用户明确要求、构建器无法写入当前格式或需要核对编辑器编译器差异时，才允许临时回退编辑器粘贴。
- 临时回退后仍须把最终脚本同步到 `scripts/BOTC.galaxy`，下次继续使用解包构建。

## 依赖与素材核验

- 基础地图只保留虚空之遗战役依赖；`BOTC.galaxy` 预期挂载 `bnet:BOTC1/1.0/188805`。
- 已上传私有依赖的完整 ID 只写入未跟踪的 `private/dependency_id.txt`，不得提交或写入文档。
- `private/`、`data/local_assets/`、账号、Cookie、Battle.net 缓存和本机绝对凭据不得进入提交。
- `assets/source/` 保存可提交原图，`assets/game/` 保存自动注入的运行素材，并记录来源。
- 新 UI 必须进入基础地图或可注入的 `assets/game/`；公开构建不依赖外部 UI 模块。
- inspect 要确认预期 UI 文件、图标和资源存在，且没有意外新增依赖。
- 发布前先单独上传正式私有依赖，再把本地 `file:Mods\...` 替换为对应 `bnet:` ID。
- 第三方二进制必须有明确版本、许可证和来源；不要提交来源不明的程序或缓存。

## 日志与实测边界

- 默认不运行 `tools/botc.cmd test`，不拉起星际 II，也不自动创建测试房间。
- 只有用户明确要求实测时才启动；若需要登录态或人工处理平台提示，交给用户完成。
- 检查 `ScriptError.txt`、`Alerts.txt`、`UI.txt`、`Text.txt`，必要时再看 `Graphics.txt`。
- 必须按本次启动时间过滤日志，不把历史错误算作本次回归。
- `ALIVE` 只表示进程存活且未发现新 `ScriptError`，不代表地图已加载或画面正确。
- 构建无 error 不等于 UI 布局、文本尺寸或实际交互通过；视觉结果需要人工确认。
- 发现脚本错误时记录首个错误、函数、行号和本次复现步骤，再回到最小修改流程。

## Changelog、文档与提交边界

- 日常代码修改完成后不立即更新 `CHANGELOG.md` 或腾讯文档。用户明确要求 Git 提交或推送时，才在提交前审查待提交差异，按 AGENTS 要求将需要记录的变化在当日分类中统一整理一次，并随代码提交；同一批改动不按单次修改重复追加。
- 推送成功后，将同日新增或调整的条目增量同步到腾讯文档「星际血染钟楼更新日志」。腾讯文档只做同日条目的查找、插入或替换，不整篇覆盖；没有可用授权或连接时明确报告未完成。
- 纯聊天、只读分析和审查不更新 changelog；用户当次明确要求立即更新时除外。
- 用户明确限定文件范围、禁止修改 CHANGELOG、docs、tools 或要求不提交时，严格遵守该范围，不自动扩大。
- 构建、检查、生成索引或审查技能本身不构成发布；不擅自修改版本号、发布记录或远端文档。用户明确要求提交 / 推送时，按上述节点处理更新日志。
- 只有用户明确要求时才执行 Git 提交、推送或发布；不得自行 commit。
- 不自动创建备份，不更新项目记忆；临时文件放入约定的 `work/` 或系统临时目录。

## 交付前检查

- [ ] 只修改了任务允许的文件，没有触碰禁改的 AGENTS、docs、tools、CHANGELOG 或 Galaxy。
- [ ] `check` 通过；需要时 `role audit` 和 Python 单元测试通过。
- [ ] `build` 成功，`inspect` 的脚本、依赖、UI、资源和整图检查均符合预期。
- [ ] 没有自动启动游戏，没有把未实测的画面描述成已验收。
- [ ] 未获明确授权时没有提交、推送、自动备份或更新项目记忆。
- [ ] 除用户要求立即更新外，日常修改没有提前更新 changelog；提交 / 推送节点已统一整理并随代码提交，腾讯文档已增量同步或明确报告未完成。
- [ ] 最终报告包含构建输出路径、关键工具结果、剩余风险和无法核验项。

## 常见失败分流

- `check` 报 BOM 或 CRLF 时，只修复目标文件编码和换行，不整文件转码。
- 报板子容量或数组越界时，回到角色索引、槽位数量和 256 步长，不扩大数组掩盖来源错误。
- 报 `TriggerCreate` 回调签名时，核对函数参数和返回类型，不新增无关包装。
- 报空格补齐或文本损坏时，检查具体差异和字符位置，避免批量格式化。
- 分离构建后所有脚本都不运行时，优先检查后定义函数是否缺少前置原型。
- `build` 无法写入 MPQ 时，先确认输出文件未被占用、StormLib 可用和路径正确。
- inspect 缺 UI 或图标时，检查基础地图与 `assets/game/`，不要恢复外部 UI 模块。
- inspect 出现意外 `file:` 依赖时，检查本地私有依赖配置，不提交本机路径。
- 游戏日志出现历史错误时先按启动时间过滤，不把旧日志当成新回归。
- 平台登录或依赖未解析由用户处理，不通过自动重启或绕过登录解决。

## 发布前额外核对

- 版本号、最终地图文件名和包内地图名按发布流程分别确认。
- 角色原图、运行素材、来源记录、规格、测试场景和相克说明齐全。
- `python -m unittest discover -s tools\tests -v` 全通过。
- 全量 `role audit` 无未处理 error；warning 有明确结论。
- 私有依赖已上传，发布地图使用预期 `bnet:` ID。
- 已知问题、主要角色变化和实测结果写入本次发布说明。
- 未获明确授权时不推送、不发布到平台、不修改远端共享文档。
- 最终差异中没有凭据、私有依赖 ID、本机绝对路径或临时调试输出。

## 最终报告应包含

- 修改文件和核心函数，不粘贴大段脚本。
- `check`、单元测试、`role audit`、`build`、`inspect` 的实际结果。
- 构建地图路径和 inspect 中依赖、UI、资源、整图检查结论。
- 未执行的游戏内实测、未验证的联机场景和剩余风险。
- 日常交付注明 CHANGELOG / 腾讯文档已延后到提交 / 推送节点；提交或推送任务报告实际更新、同步结果及 Git / 发布结果，未获授权的动作明确写未执行。
- 任何无法核实的函数名、规则或环境依赖，不把猜测写成事实。
