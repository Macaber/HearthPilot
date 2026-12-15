**简体中文** | [English](README.en.md)

# HearthPilot 实时建议与 Windows 自动操作客户端

浮窗适用于《炉石传说》37.2.2 标准模式。客户端持续读取官方 `Power.log` 中的 `GameState`、`PowerTaskList`，并通过 `LoadingScreen.log`、`Decks.log` 和 `GameNetLogger.log` 跟踪菜单与对局状态。浮窗显示回合建议、留牌和发现选择、斩杀提示、胜率与对手牌组推断，并在 Windows 平台上支持基于 Win32 `SendInput` 的自动打牌与自动续局（默认关闭，需手动开启）。

## 启动

使用带 Tkinter 的 Python 3.10 或更高版本及 .NET 10 SDK。将已校验的 `hearthpilot-r12a-eotv3-mild-18k.pt` 放入 `checkpoints/`，从仓库根目录运行以下命令。依赖及检查点详见[项目说明](../README.md)。

~~~sh
python -m pip install -r requirements.txt
dotnet build exp/Experiment.csproj -c Release
python client/overlay.py
~~~

浮窗默认使用 `config.example.json`。如需调整牌组、后端或自动操作参数，可将其复制为同目录下的 `config.json`。客户端会自动配置 `log.config` 以及 `client.config` 中的日志大小限制（取消上限）。若游戏已经启动，请手动重启游戏以加载新的日志配置。可在浮窗中选择 `Logs` 目录，也可打开已有的 `.log` 文件离线回放。

- `F8` 显示或隐藏浮窗。
- `F9` 切换鼠标穿透。关闭穿透后可拖动标题栏、切换配置或使用「建议」「胜率」按钮。
- `F10`（Windows）开启或暂停自动打牌。
- `F11`（Windows）开启或暂停自动续局（自动从主菜单/对战界面开始下一局匹配）。

macOS 上可安装 `pyobjc-framework-Cocoa` 和 `pyobjc-framework-Quartz`，以启用原生窗口样式、鼠标穿透和全局快捷键（macOS 仅支持只读建议与演练模式，不支持 Win32 鼠标执行）。

## Windows 自动操作与安全机制

Windows 自动操作基于纯 `ctypes` Win32 `SendInput` 实现，无需额外安装第三方自动化库。可在不启动真实点击的情况下通过浮窗的「演练」按钮验证识别与坐标逻辑。

1. **启动前窗口与坐标诊断**：启动《炉石传说》后，在仓库根目录运行以下命令检查窗口句柄、客户区尺寸与 4:3 映射坐标：
   ~~~sh
   python -m client.win_input --check
   ~~~
2. **管理员权限（UIPI）说明**：如果《炉石传说》或战网以管理员权限启动，而 Python 以普通权限运行，Windows 会拦截 `SendInput` 注入（日志/状态栏将提示权限错误）。请确保两者以相同权限运行，或以管理员身份启动命令行运行 `python client/overlay.py`。
3. **手动接管安全暂停**：开启 `pause_on_user_move`（默认开启）时，自动操作期间若检测到物理鼠标移动超过 `user_interrupt_px`（默认 `120` 像素），将立即自动释放鼠标按键并暂停自动打牌，按 `F10` 可恢复。
4. **`config.json` 中 `automation` 配置项**：
   - `enabled` / `auto_queue` / `dry_run`：启动时默认是否开启自动打牌、自动续局、演练模式（默认均为 `false`）。
   - `require_foreground` / `auto_focus_window`：是否要求《炉石传说》窗口处于前台，以及是否自动置顶窗口。
   - `auto_queue_deck_slot`：进入对战选牌界面时可选自动点击的槽位（`1`–`9` 对应第一页 3×3 套牌位置，或设为 `"auto"` 根据当前配置名匹配 `Decks.log`，设为 `null` 则直接点击当前选中的套牌开始匹配）。
   - `layout_overrides`：若不同分辨率或自定义界面存在像素偏移，可配置 `{"offset_x": 0, "offset_y": 0}`，或直接覆盖特定归一化 4:3 锚点（如 `{"end_turn": [0.917, 0.458], "menu_tournament_play": [0.816, 0.801]}`）。

## JSON 决策协议

客户端通过标准输入和标准输出与 `autostone_advisor_bridge.py` 通信，每行传输一个 UTF-8 JSON 对象。后端首先输出 `status` 为 `ready` 的消息，之后每条请求对应一条响应。请求包含 `type` 和从日志重建的对局状态。

| `type` | 用途 |
| --- | --- |
| `advise` | 推荐当前回合的动作和后续顺序 |
| `choose` | 推荐发现或抉择选项 |
| `mulligan` | 推荐起手留牌 |
| `winrate` | 估算当前局面的胜率 |
