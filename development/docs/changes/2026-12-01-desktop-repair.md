# Windows 键盘输入修复

桌面工具改用 Windows SendInput 发送文本和按键。type 支持 Unicode，press 保留组合键和带 Shift 的符号。两个动作都必须带当前前台窗口的 window_id，可从 observe 返回的 active_window_id 取得。回执报告 Windows 接受的事件数，应用是否已处理输入仍需观察实际结果。部分发送失败时尝试释放已按下的按键，并返回工具错误。

```mermaid
flowchart LR
    A[模型选择窗口和键盘动作] --> B[核对当前前台窗口]
    B --> C[Windows SendInput]
    C --> D[返回接受事件数或错误]
```

生产文件为 src/clearact_lite/tools/desktop.py，既有工具名和注册入口沿用。原型通过 CLEARACT_DESKTOP 启用。前台切换受 Windows 管理，调用系统注入接口前检查窗口 ID。系统接收输入前仍可能发生焦点变化。截图以路径交给模型。

```text
src/clearact_lite/tools/
└── desktop.py                    Windows 键盘事件及前台窗口检查
development/
├── tests/test_desktop.py          键盘参数及 Shift 符号回归
└── docs/
    ├── ARCHITECTURE.md            完整项目文件树及模块职责
    ├── CONTRACTS.md               桌面键盘的参数和回执
    └── changes/
        ├── 2026-12-01-desktop-repair.md
        └── 2026-12-01-reliability-audit.md
```

桌面独立测试窗通过正式工具注册表实测收到 `ClearAct 中文X`，退格后为 `ClearAct 中文`。Shift+1 在当前中文输入法下产生全角感叹号。传入错误的窗口 ID 时拒绝发送，输入框内容保持原样。一次主动聚焦尝试被 Windows 拒绝，随后在确认测试窗口位于点击点后，通过点击取得焦点完成输入复测。完整回归 89 项和 Ruff 通过。原始记录在 development/records/evals/desktop-repair-20261201。

本地模型另行复测。100096 token 加载时报告计算缓冲区分配失败。32768 token、部分 GPU 卸载、关闭 MTP 推测解码后成功加载，但真实三模块任务的首个模型请求 360 秒超时。随后用同一模型适配器发送无工具短请求，45 秒仍超时。生成用量未知。桌面代码在三模块请求运行时补齐了按键兼容性，模型验收记录的源码一致性检查也未通过。模型任务日志在 development/records/evals/reliability-repair-20261201-model-partial-gpu，短请求记录在本轮桌面修复记录目录。加载使用临时配置，持久化工作台设置保留原值。
