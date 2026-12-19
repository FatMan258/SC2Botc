# 大厅侧配置清单（编辑器手工项）

返回 [AGENTS.md](../../AGENTS.md)。构建流程与编辑器边界见 [workflow.md](workflow.md)。

本文只覆盖必须在星际 II 编辑器里手工配置的「大厅侧」项目：玩家属性、游戏变体与队伍布局。
这些项仓库不接管——`tools/build_map.py` 只替换包内脚本、`Triggers` 并注入 `assets/game/` 与
`data/local_assets/` 素材，不读写地图信息、游戏变体与玩家属性，也没有对应的自动校验。

## 1. 菜单路径与 Access 取值

| 对话框 | 编辑器路径 | 用途 |
| --- | --- | --- |
| 玩家属性（Player Properties） | `地图（Map）→ 玩家属性…` | 逐玩家定死 Color / Race 等默认值 |
| 游戏变体（Game Variants） | `地图（Map）→ 游戏变体…` | 左侧选变体，右侧分组 `Player Attributes` / `Game Attributes` / `Mode` / `Teams`；每行右侧 `Access` 决定大厅能否改 |

`Access` 三种取值：

- **Unlocked**：大厅可见、可改。地图里的值只是初始值，房主和玩家都能在房间里改掉。
- **Locked**：大厅可见、不可改。房间显示地图设定的值并灰掉，玩家只能看不能用。
- **Hidden**：大厅不显示。房间完全看不到这一项，固定使用地图设定的值，玩家也无从修改。

`Mode`（模式）与 `Teams`（队伍）两组没有 `Access` 下拉，无法隐藏，只能靠减少可选项收敛，见第 4 节。

## 2. 玩家侧隐藏（Game Variants → Player Attributes）

在 `Player Attributes` 分组里按玩家逐行设置，每个玩家行（Player 1 … Player N，含空位行）都要单独勾一次：

- [ ] `Handicap`（每行）：`Hidden`
- [ ] `Color`（每行）：`Hidden`
- [ ] `Race`（每行）：`Hidden`

替代做法（更彻底，建议与上面叠加）：在 `地图（Map）→ 玩家属性…` 里把每个玩家的 `Color`、`Race`
定死为具体值。定死之后大厅即使显示该项也改不了——只有 `(Any)` 才允许玩家自选；
这两项一旦是具体值，房间里就没有可选的余地。

## 3. 游戏属性隐藏（Game Variants → Game Attributes）

同一对话框的 `Game Attributes` 分组：

- [ ] `Game Duration`：`Hidden`
- [ ] `Locked Alliances`：`Hidden`（也可以设 `Locked`，见第 4 节）
- [ ] `Game Privacy`：`Hidden`

游戏速度（`Game Speed`）与延迟（`Latency`）也在同一分组：两项不参与脚本判定，
保持 `Unlocked` 让房主按习惯调整，或一并设为 `Hidden` 统一走地图默认值，二者都可以。

## 4. 模式与队伍（没有 Access 开关）

`Mode` 与 `Teams` 两组隐藏不了，只能减少可选项：

- [ ] 变体只保留一个「真人说书」，其余变体不使用（未使用的变体不要在大厅出现）。
- [ ] 队伍布局只保留一套「说书人 / 玩家」，不做第二套布局。
- [ ] `Locked Alliances` 设为 `Locked` 或 `Hidden`，防止房间用自由结盟打乱这两支队伍。
      `Hidden` 更干净；`Locked` 会保留一个可见但不可改的「已锁定」状态，便于房主确认。

**队伍 1 的语义不能改。** `BOTC_TeamTellerSeat()`（见 [../../scripts/BOTC.galaxy](../../scripts/BOTC.galaxy)）
取队伍 1 里在座的真人中玩家号最小的那个作为说书人，只在首次进游戏
（`BOTC_InitMode`）时调用一次。因此队伍布局与「队伍 1 = 说书人」的映射只能锁、不能改：
不拆队、不换号、不改队名指向，也不要让说书人与玩家落到同一队。

## 5. 改完之后

- 编辑器保存会整图重写，必须在编辑器里「另存为新基础图」，再用新基础图重新跑
  `tools/botc.cmd inspect` 与 `tools/botc.cmd build`；不要让编辑器保存或 Test Document
  覆盖正式构建地图（边界同 [workflow.md](workflow.md) 3.3）。
- 补丁说明（Patch Notes）与地图名等本地化内容不在本文范围，仍按
  [workflow.md](workflow.md) 1.1 的 `assets/game/` 做法与 Battle.net Info 维护。

## 6. 一次性勾选清单

- [ ] `Map → 游戏变体` 只保留「真人说书」一个变体
- [ ] `Player Attributes`：每个玩家行的 `Handicap` / `Color` / `Race` = `Hidden`
- [ ] `Map → 玩家属性`：`Color`、`Race` 定死为具体值（不留 `(Any)`）
- [ ] `Game Attributes`：`Game Duration` = `Hidden`
- [ ] `Game Attributes`：`Game Privacy` = `Hidden`
- [ ] `Game Attributes`：`Locked Alliances` = `Hidden`（或 `Locked`）
- [ ] `Teams` 只保留「说书人 / 玩家」一套布局，队伍 1 仍为说书人
- [ ] 游戏速度、延迟按需保持 `Unlocked` 或一并 `Hidden`
- [ ] 另存为新基础图，重新运行 `inspect` 与 `build` 核对
