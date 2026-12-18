# BOTC 规范化工具链

这套工具用于绕开银河编辑器的脚本粘贴步骤：保留原地图的触发器、地形和资源，只替换
`MapScript.galaxy` 中的自定义脚本区段，输出新的测试地图。

工具不会自动创建备份，也不会修改 `BOTC_项目记忆.md`。

## 环境

- Python：`py -3`、`python`，或通过 `BOTC_PYTHON` 指定解释器
- StormLib：`tools\vendor\StormLib.dll`
- Galaxy 检查器：`tools\vendor\galaxy_checker`（galaxy-checker 0.1.0，GPL-3.0）
- 官方 Galaxy 库：`tools\vendor\galaxy_libs\98370`（Build 98370 精简集）
- 正式脚本：`scripts\BOTC.galaxy`
- 基础地图：`base\BOTC.map`
- 构建输出：默认仓库根目录的 `work/`

路径可以通过环境变量覆盖：

```powershell
$env:BOTC_MAP = (Join-Path $PWD "base\BOTC.map")
$env:BOTC_SCRIPT = (Join-Path $PWD "scripts\BOTC.galaxy")
$env:BOTC_BUILD_DIR = (Join-Path $PWD "work")
$env:BOTC_SC2_ROOT = "C:\Program Files (x86)\StarCraft II"
$env:BOTC_GALAXY_LIBS = "D:\tools\galaxy-checker-oss\libraries\blizzard\98370"
```

`BOTC_GALAXY_LIBS` 可指向完整官方库目录。内置精简集不含 `packages/`，
地图检查会回退到包内已保存的 `MapScript.galaxy`；指向完整目录后才会用
`Triggers` 在内存中重建整图脚本。

如果 Python 不在 `py` 或 `PATH` 中，可设置 `BOTC_PYTHON`，或创建不会提交的
`tools\python.local.cmd` 并设置该变量。

StormLib 固定为官方 v9.40 x64 版本，版本、发布包校验值和 DLL 校验值记录在
`tools\vendor\StormLib-VERSION.txt`。

## 常用命令

可以直接使用批处理入口：

```powershell
tools\botc.cmd doctor
tools\botc.cmd inspect
tools\botc.cmd check
tools\botc.cmd check --fast
tools\botc.cmd build
tools\botc.cmd index
tools\botc.cmd agents lint
```

等价的完整命令：

```powershell
py -3 tools\botc.py inspect
py -3 tools\botc.py check
py -3 tools\botc.py build
py -3 tools\botc.py index
py -3 tools\botc.py agents lint
py -3 tools\botc.py test "work\地图.SC2Map"

# 构建唯一正式地图
py -3 tools\botc.py build --out work\BOTC_BOTC1.SC2Map --split-script
```

`test` 会从 `DocumentInfo` 自动识别 `Void.SC2Campaign` 并传入 `-meleeMod Void`，
默认观察 90 秒，至少观察 65 秒后才会报告结果。

如果画面停在网易账号登录或“无法运行游戏”，说明直接启动没有继承平台登录态；
先登录 Battle.net 再测试。
工具报告 `ALIVE` 只表示进程存活且没有新的 `ScriptError`，仍需要目视确认地图画面。

`doctor` 会检查 Galaxy 脚本、基础地图、StormLib 和 SC2 启动器。

`check` 分成两层：项目专有规则（BOM/CRLF、板子数组容量、`TriggerCreate`
回调签名、空格补齐损坏、静态文案 `text` 对象和关键清理顺序）和内置
galaxy-checker 的语法、类型与语义检查。需要只跑项目规则时加 `--fast`。

`inspect` 除了列出包内成员和依赖，还会用 galaxy-checker 按图内依赖检查
整张地图；有 error 时返回非零退出码。

`index` 解析 `scripts\BOTC.galaxy` 的函数定义，按脚本中的分隔横幅推断分区，
生成默认不提交的 `work\code_index.md`，包含行号和函数名。可用
`--script PATH`、`--out PATH` 覆盖输入和输出。

`agents lint` 检查 `AGENTS.md` 行数预算、`docs\agents\` 必需文档、6 个项目
技能和 3 个审查 agent 的 frontmatter/行数，并校验这些文档中的相对链接、
显式 `BOTC_` 函数引用及 `botc` 顶层命令。失败时输出 `ERROR:` 并返回 1；
可用 `--root PATH` 检查指定项目根目录。

`build` 会先运行源码检查，再复制基础地图、替换自定义脚本、回读校验并输出新地图。
公开基线已经内嵌 UI，不需要外部 UI 模块。

`bank_audit.py`（独立脚本，不属于 `botc.cmd` 子命令）离线读取玩家本机的
`BOTCSave2.SC2Bank` 明文 XML，输出键值、不变式（`stats/t == stats/g + stats/e + stats/s`、
评分区间、积分非负、`match/n <= stats/t`）、`acct` 版本 / 序号 / 校验状态、`match` 最近场次、
「可信门控」结论（`trusted` / `trusted_t`）、异常项与修复建议：

```powershell
py -3 tools\bank_audit.py "%USERPROFILE%\Documents\StarCraft II\Banks\BOTCSave2.SC2Bank"
py -3 tools\bank_audit.py <存档> --json
py -3 tools\bank_audit.py <存档> --fix --out <另存路径>
```

`--fix` 只做补齐与对齐（重算 `stats/t`、补 `acct/ver`、重算 `acct/sig`、`vfy` 归 1），
不动积分余额与商品权益，原档先备份为 `*.orig`。有 L2 不一致信号时不会把 `acct/vfy` 归 1，
也从不写 `match` 章节、不新增场次。退出码 0 = 通过 / 老档，1 = 有不一致，
2 = 读档失败。校验和算法与 `scripts\BOTC.galaxy` 的 `BOTC_AcctHash()` 必须逐位一致，
改动一侧时另一侧要同步并跑 `tools\tests\test_bank_audit.py`。

`build` 与 `test` 生成测试地图后会自动删除同目录中早于今天的旧测试地图：只处理
`work/`、`work/test/`（以及 `quick_sync.ps1` 的 `Maps\Test`）里按
`血染钟楼_build_` / `botc-test-` / `BOTC_sync_` 加 `yyyyMMdd-HHmmss.SC2Map`
命名的文件，先打印待清理清单再报告删除数量与失败项；当天地图、`base/`、源码和
手放文件不会被删除。实现在 `tools/map_cleanup.py`。

构建器会递归注入 `assets\game\` 中的仓库素材，并在存在
`data\local_assets\` 时继续注入其中的仅本地素材；两类文件都会逐文件回读校验。
`assets\source\` 只保存原图，不进入地图包。额外指定本地目录可使用：

```powershell
tools\botc.cmd build --local-assets "D:\local\my-assets"
```

完全禁用素材注入：

```powershell
tools\botc.cmd build --no-local-assets
```

构建前会先跑一遍图标兜底派生（见下节），派生产物只作为最低优先级素材注入；
不需要兜底时加 `--no-derived-icons`。

## 图标兜底派生与盘点

角色 148 之后的新角色常常只入库了身份图，缺 85×85 夜序图和 48×48 token 图。
构建器会在收集素材之前补齐缺的那部分：

- 缺 `botc_night<role>.dds` → 用该角色图派生 85×85、未压缩 BGRA、
  128 字节标准头、29,028 字节的夜序图。
- 缺 `botc_tk<token>.dds` → 用对应角色图派生 48×48、未压缩 BGRA、9,344 字节的 token 图。
- 输出目录 `work/derived_assets/`，不提交、不进 Git LFS；每次构建按同样规则重算。

素材优先级固定为「基础地图 > `assets\game` > `data\local_assets` > 构建期派生 >
空白/纯文字」，派生只补缺，绝不用派生文件覆盖专用素材。

角色图来源优先 `assets\source\role_<id>_*.png`（保持透明背景、等比缩放、不拉伸，
多余部分留透明边），没有原图再解码 `assets\game\botc_role<id>.dds`（支持未压缩 32 位
BGRA 与 DXT1/DXT5，仓库里的角色图是 256×256 DXT5）。

token 图按脚本 `g_tokIcon` / `g_tokRole` 映射到角色，不按文件名后缀猜：
`g_tokRole[177] = 167`（梼杌）、`g_tokRole[220] = 177`（天使）、
`g_tokRole[222/223] = 178`（革命者）这类后缀与角色号错位的槽位必须读表配对。
通用 / 空图标 token（10、18、22、176、212、224 等 `g_tokRole = -1` 或图标为空）跳过；
173 / 175 固定映射到 130，不生成独立素材；143..146 占位跳过；
301..500 自定义角色沿用基底图；501..1000 没有定义，跳过。

单独盘点（默认只读，不写文件）：

```powershell
tools\botc.cmd icons
py -3 tools\botc.py icons --apply
py -3 tools\botc.py icons --apply --out work\derived_assets
```

`icons` 会按角色图 / 夜序图 / token 图分组打印「专用素材 / 已派生 / 可由兜底派生 /
源图不可用 / 无法判定 / 缺失且不可派生」的数量与明细；加 `--apply` 才写文件，
并逐条打印生成与跳过清单。基础地图读不出来（例如只拿到 Git LFS 指针文件）时，
地图内资源按「无法判定」处理，不误报缺失。

### DXT5 / BC3 压缩（可选，默认关闭）

默认派生是未压缩 BGRA（夜序 29,028 / token 9,344 字节）。需要压缩时显式开启：

```powershell
py -3 tools\botc.py icons --compress                 # 输出到 work\derived_assets\dxt5
tools\botc.cmd build --compress-icons                # 构建期派生直接用 DXT5
```

- 压缩入参是同一张角色图，缩放规则与默认派生一致（等比 contain、透明留边）。
- 逐文件报告：角色图来源与字节数、目标尺寸、未压缩 → 压缩字节数、节省比例、
  透明边缘风险（半透明像素数、跨透明边界的块数；DXT5 的 alpha 只有 8 级，
  跨界块可能出现深色描边）。
- `icons --compress` 只写 `<out>\dxt5\` 子目录，不替换默认未压缩派生；
  专用素材（基础地图 / `assets\game` / `local_assets`）一律不动。
- 当前检出没有真实 LFS 素材，实跑会显示 0 个可压缩项；编码器本身由合成测试覆盖
  （头、长度、回读、透明边）。

### 复用角色图（可选，默认关闭）

派生需要能解码角色图。角色图只有无法解码的 DDS、或者你不想再生成缩放版时，
可以把角色图原样复制成夜序 / token 素材：

```powershell
py -3 tools\botc.py icons --reuse-role-image          # 输出到 work\derived_assets\reuse
tools\botc.cmd build --reuse-role-icons
```

- 优先级：专用素材 > 等比派生（默认）> 复用角色图（仅派生不可用时）> 空白/纯文字；
  能派生的图标不会被复用覆盖，专用素材永远不动。
- 画质风险：SC2 图片控件只裁剪不缩放，256×256 角色图塞进 85×85 / 48×48 控件
  只会显示中心一小块（85 约保留 11%、48 约保留 4% 画面），并且没有 mipmap，
  缩小时可能发虚。因此默认关闭，只作应急兜底。

### 构建期图片校验

构建收集素材时会逐个校验 `.dds` / `.png` 的 magic 与头部：LFS 指针文件
（约 130 字节文本）、0 字节空文件、非法或截断的 DDS、缺少 IHDR 的 PNG
都会让构建直接失败，并给出文件与修复方式（先 `git lfs pull`，仍失败就重新导出）。
这样「指针文件被当图片打进地图却不报错」的缺口不会再把空白图标带进包内。

## 黑名单

黑名单句柄列表直接维护在主脚本 `scripts/BOTC.galaxy` 的 `BOTC_Init()` 末尾：

- `g_banHandleN` 是实际条数，`g_banHandle[i]` 是第 i 条句柄片段（最多 32 条）。
- `BOTC_BanCheck()` 在 `BOTC_Init()` 末尾自动执行，遍历真人座位 2..13，
  按 Battle.net 句柄子串匹配（区分大小写），命中就公屏播报并踢出。
- 修改名单后重新构建即可生效，不需要任何外部私有依赖。

创建角色规格：

```powershell
py -3 tools\botc.py role new --index 148 --name "新角色" --team townsfolk --alignment good
py -3 tools\botc.py role list
py -3 tools\botc.py role audit roles\role_148.json
```

一句话角色草稿使用受约束 DSL，不由模型直接生成 Galaxy：

```powershell
tools\botc.cmd design prompt "每个夜晚，你要选择一名存活玩家：你得知他是否是爪牙。"
tools\botc.cmd design validate roles\role_dsl.example.json
tools\botc.cmd design compile roles\role_dsl.example.json --out role_plan.md
```

详细设计见 `docs\ROLE_DSL.md`。

阵营代号：

| 名称 | 代码 |
| --- | --- |
| townsfolk | 0 镇民 |
| outsider | 1 外来者 |
| minion | 2 爪牙 |
| demon | 3 恶魔 |
| legend | 4 传奇 |
| journey | 5 奇遇 |

## 新角色标准流程

1. 创建 JSON 规格，先确定索引、阵营、行动类型、目标数、夜序和板子归属。
2. 接入 `g_roleName`、`g_roleTeam`、`g_roleAlign`、`g_roleTag`、`g_roleTargets`、`g_roleAct`。
3. 接入 `g_noAllFirst`、`g_noAllOther`；被动或触发型角色不要硬塞进普通夜序。
4. 接入能力文本、详情页区间、图标和资源文件。
5. 新增 token 时同时接 `g_tokName`、`g_tokShort`、`g_tokIcon`、`g_tokRole`、专属死亡 token 和所有清理路径。
6. 主动能力必须走统一能力层：真身、拥有能力、是否生效、实际生效座位分开判断。
7. 身份变化统一走 `BOTC_SetSeatRole()`，离场清理统一走 `BOTC_SourceGoneCleanup()`。
8. 检查换座位、换说书人、第二局重置、中毒、醉酒、死亡、取消、无效目标和多面板并发。
9. 运行 `botc.py check` 和 `role audit`，通过后运行 `botc.py build`。
10. 用 `botc.py test` 启动构建产物，检查是否产生新的 `ScriptError.txt`。
11. 用构建产物进游戏验收，不直接用编辑器保存自动构建地图。

黑名单维护只修改 `scripts/BOTC.galaxy` 中 `BOTC_Init()` 末尾的 `g_banHandle`
列表并重新构建。Bank 相关文件仍留在主图中。

白天公开发动能力统一进入【声称】按钮及 `BOTC_Declare*()` 流程。不得制作只有真实角色
可见的专用按钮；假声称者也必须看到同样的入口和反馈流程。

## 角色规格审核

`role audit` 会检查：

- 索引、名称、阵营和阵营倾向。
- 目标数、行动类型、首夜和其他夜晚顺序。
- 能力文本和详情页入口。
- token 槽位及其角色绑定。
- 专属死亡 token。
- 固定板子中的登记情况。
- 规格里声明的必备函数和实现符号。
- 规格 `artwork` 声明的角色图 / 夜序图 / token 图：存在性、DDS 头与尺寸、字节数。
  结论分三种——「有专用素材」（尺寸 / 格式 / 字节数不符才报 error）、
  「可由兜底派生」（只 warning，构建时会自动补）、「确实缺失且不可派生」（error；
  规格在 `artwork.source` / `prompt` 里写明「尚未提供 / 未入库 / 待补 / TODO」时降为 warning）。
  没有 `artwork` 字段的老规格照旧不检查，`--map` 不可用时地图内资源按无法判定处理。

规格文件是验收契约，不是自动生成角色逻辑的魔法文件。复杂能力仍应人工实现，再通过审核。

## 禁区

- 不要把整个 `MapScript.galaxy` 替换为 `scripts\BOTC.galaxy`。
- 不要在采用直写构建后随意让编辑器重存整图。
- 不要把 Trigger XML 生成路线和自己的正式脚本路线混用。
- 新角色索引一旦超过 147，必须同步所有角色数组、扫描循环和索引表。

## 自检

```powershell
py -3 -m unittest discover -s tools\tests -v
py -3 tools\botc.py agents lint
py -3 tools\botc.py index
```

`agents lint` 未通过时不要把文档改动视为完成；`index` 只验证索引可生成，
产物位于已忽略的 `work\`，不需要提交。
