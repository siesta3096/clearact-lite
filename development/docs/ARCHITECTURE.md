# 架构 0.1.0：工作事实、独立子代理与有界诊断

只保留红色完全控制模式。模型选择工具和执行策略；已授权90%自动压缩、文件计划/子代理、分段编辑及容量续跑。2026-10-27接入主代理按需诊断、重复错误及不变观察的有界止损。无额外任务审批模型，完整规则见 [RULES.md](RULES.md)。

## 模块总表

| 板块 | 职责与本轮变化 |
| --- | --- |
| settings / bootstrap | 配置模型、容量和诊断预算，装配工具与可选的 Windows 桌面实例工厂 |
| core | 公共消息、图片引用、读取区间、事件、用量、计划、ToolFact/RecoveryState、浏览器诊断、结构化交接与增量历史 |
| application | CLI 和工作台共用的任务入口，管理输入、桌面工具、分支、父子用量及按事件读取交付与恢复记录 |
| runtime.runner | 主代理和子代理共用执行循环，轮内补读新事件，执行前核对完整事务，处理停止、容量续跑和用量 |
| runtime.reliability | 处理指定输入失败，区分重复读取、画面不变和同一文件版本上的重复空写 |
| runtime.delegation | 规划依赖和独立子任务，同计划同任务可取回旧报告，按父话题的新指令恢复暂停的诊断 |
| context.budget | 匹配模型、工具和消息前缀的实报输入，估算新增内容及图片开销 |
| context.turns | 依用户消息和本轮输入建立边界，按来源、版本与实际区间识别可复用的已读页 |
| context.builder / compaction | 按用户轮次引用可见长页，候选归档确实减小请求且能容纳时才保存，保留需求、交接和回查坐标 |
| providers | 兼容 HTTP/SSE，在工具回执后临时组装模型的图片输入 |
| tools | 默认十五项工具，按任务临时注册第十六项 desktop_action，沿用 Schema 和 ToolResult |
| storage.inputs / tools.reading | 识别用户本轮给出的绝对路径，限定只读范围，让实际返回的正文与后续游标一致 |
| integrations | 懒启动真实Playwright与MCP；共享会话，页面创建即被动捕获原始错误，动作与诊断留原始分支 |
| tools.desktop / desktop_view | Windows 窗口、截图、画面编号、坐标换算、前台目标核对和真实键鼠输入 |
| storage | SQLite 保存完整事件，按话题边界查询摘要，管理截图、写前快照、版本、附件与写锁 |
| gateway / cli | 本地 HTTP v1、事件流和命令行入口，共用 Application |
| web.app / capabilities | 话题、草稿与附件隔离，实时输出、停止、恢复、交付、桌面开关、浏览器及 MCP 操作 |
| web.conversation | 按用户轮次增量追加对话，折叠工具过程，展示失败、未执行、暂停、答复和用量 |
| development | 与Agent本体分开；测试、失败、用量、图、完整职责树及授权实施方案 |

## 总运行流程图

```mermaid
flowchart TD
    U[用户任务、附件和本轮桌面开关] --> A[Application 记录指定输入并装配本轮工具]
    A --> C[补读新事件，整理需求、历史、画面和用量]
    C --> B{占用达到 90% 且允许自动归档？}
    B -->|是| I[只采用能放入窗口并降低估算的归档，否则保持原请求]
    I --> K{能容纳本次输入和预留输出？}
    B -->|否| K
    K -->|是| M[调用模型，按需附一张窗口画面]
    K -->|否| E[保留历史并说明容量不足]
    M --> D{模型返回什么？}
    D -->|工具调用| G{本次请求能否执行}
    G -->|可以| T[执行文件、子代理、浏览器、MCP 或桌面动作]
    T --> H[写入完整回执和变更，工作台更新同一行执行过程]
    H --> Q{本轮有无进展？}
    Q -->|正常或首次空写| C
    Q -->|同一文件版本默认两次空写| P
    Q -->|同一观察默认四次不变| L
    G -->|指定输入失败后转查其他文件或重复确定性失败| R[记录未执行原因，模型决定如何改正]
    R --> L{诊断预算可用？}
    L -->|有| C
    L -->|无| P[保存完整断点并停止本轮]
    D -->|输出容量截断| O[保留已完成动作，跳过不完整参数]
    O --> C
    D -->|正常回答| F[回答、文件交付及实际验证范围]
    P --> Z[释放本轮文件授权和桌面控制，保留分支记录]
    F --> Z
    E --> Z
    Z --> V[显示本轮结果或暂停原因，按需查看过程、文件和完整记录]
```

用户给出的本地绝对路径仅对本轮的文本和文档读取生效。工具按模型可见长度返回连续分页。更改读取参数时，重复判断依据同一版本上实际覆盖的字符区间。详见[文档读取修改图与实测](changes/2026-12-22-document-inputs.md)。

桌面视觉沿用同一工具循环。模型选择是否读取画面、发送输入或再次查看。停止、异常和超时同样释放临时工具。执行记录中的截图在用户展开时读取。详见[桌面修改解释图与实测](changes/2026-12-22-desktop-vision.md)。

子代理是工具层内的一次受委派执行，同样使用Runner，但有独立消息分支；返回有界接口/未完成项/首尾报告和完整历史坐标给主代理。模型先列文件职责和公共接口，再决定逐项委派及整合。当前子代理单层串行，非多进程同时加载多份模型。主循环仍只有一个用户任务入口。

工作台收到事件通知后按话题游标补读变化。每轮默认展示提问、最多一行工具过程和最终答复。打开过程可核对调用、失败和未执行原因，右侧执行记录保留事件及下载入口。实时输出按需打开，临时草稿在当前标签页内按话题分开。见[本轮修改图、体验对照和验证范围](changes/2026-12-27-quiet-workbench.md)。

2026-11-08将history_read/task_checkpoint保留为基础交接能力；计划tools只选择其他执行工具，空数组表示不选其他工具。新task.assignment.effective_tools记录实际集合；权限和写入路径约束不变。计划说明建议明确接口提供者/消费者和共享入口整合负责人，没有新增执行阶段或审查模型。本轮回归87项通过，模型恢复后真实三模块任务、实际接口交接和独立Edge验收通过（133.516秒、39次调用）；首次连接失败保留，大型任务可靠性仍未证明。见[修复说明和解释图](changes/2026-11-08-handoff-baseline.md)。

## 上下文与本地参数

触发占用率为（输入估算＋输出预留）/配置容量。优先匹配同模型、同工具定义与同消息前缀的服务实报输入，加新增内容界限及余量。无匹配时采用保守字节估算。归档只处理完整事务，保留系统消息、全部用户原文、当前输入范围内的最近写入和最后事务，60% 为软目标。文件版本和历史引用可回查。

带入新文件后，早先的执行记录作为历史保留。新一轮可在未重新上传时沿用已读证据。压缩优先尝试保留输入原页所属的完整工具事务，放不下时缩小保留范围并提供原文坐标。没有新授权也不会重新读取外部文件。暂停到用户下一次发言的时间不再占用新一轮诊断预算。见[返工流程与实测](changes/2026-12-24-rework-context.md)。

分段追加核对UTF-8字节位置，每块完整调用独立落盘并先快照。输出截断不执行半截JSON，也不自动重放已完成外部动作；容量续跑重新提交整理后的messages，不默认卸载/重载模型。普通错误由模型按需处理；已知无变化确定性错误进入有限诊断和断点停止，不自动重放动作。整轮超时和停止始终可用。

独立子历史降低主请求携带源码的负担，但每个子代理仍需要工具定义与用户要求，总token可能增加。本轮参数比较只覆盖当前机器/模型的少量样本，不能声称找到全局最优或保证所有复杂任务成功。

完整原始消息、模型响应、父子调用用量、动作结果、快照、旧分支均保留。父 RunResult 累计主子调用，未知用量是 null。分支共享工作区文件，文件恢复无法撤销浏览器、MCP 或桌面应用中的外部操作。

本轮恢复索引测试覆盖同一分支的已归档与未归档场景；跨子分支恢复对父上下文的同步尚未验证。本机保存的整轮超时在真实游戏1448.828秒正常结束后，由600秒调整为1800秒，其他保存配置未改；代码默认值仍为600秒。重启工作台加载本轮代码和保存配置，无需重载本地模型。

文本写入先比较实际字节，只有发生变化才保存快照和替换文件。重复读到仍在请求中的相同长页时，可以引用前一次正文。长文件读取后的短提醒只在有预算时随下次请求发送。参见[空写与长文返工实测](changes/2026-12-24-write-recovery.md)。

## 完整源码与文档文件树

以下为全部受维护文件与职责，历史批次快照保持原内容。私有配置、缓存和生成现场在后面单列，不混入Agent本体。

```text
clearact-lite/
├── development/
│   ├── docs/
│   │   ├── changes/
│   │   │   ├── 2026-11-19-desktop.md                                                                  Windows 桌面原型、操作流程和验证边界
│   │   │   ├── 2026-12-01-desktop-repair.md                                                           Windows 键盘修复、操作流程和实测
│   │   │   ├── 2026-12-01-reliability-audit.md                                                        全功能验收清单及修复前失败现场
│   │   │   ├── 2026-12-02-decomposition-strategy.md                                                  实现分工与整合提示调整及借阅台对照验收
│   │   │   ├── 2026-12-11-topic-switch.md                                                             切换话题时的文件恢复控件、旧响应与 Edge 验收
│   │   │   ├── 2026-12-13-workbench-and-handoff.md                                                    验收证据交接、游标刷新、侧栏按需渲染与复测
│   │   │   ├── 2026-12-22-desktop-vision.md                                                            桌面视觉操作图、修改文件职责、实测用量与限制
│   │   │   ├── 2026-12-22-document-inputs.md                                                          文档读取修复图、修改树、历史失败回放和验收记录
│   │   │   ├── 2026-12-24-rework-context.md                                                         返工轮次、输入证据保留、本地模型对照及未通过项
│   │   │   ├── 2026-12-24-write-recovery.md                                                          空写处理、长文请求与交接回归
│   │   │   ├── 2026-12-27-quiet-workbench.md                                                                 工作台修改图、分支与归档修复、离线对照结果和使用限制
│   │   │   ├── 2026-12-03-browser-evidence.md                                                        浏览器稳定证据比较、止损和原始回执回放
│   │   │   ├── 2026-10-22-capabilities-tree.txt                                                             本轮完整逐文件职责树快照
│   │   │   ├── 2026-10-22-capabilities.md                                                                   本轮解释图、实际验证、用量与未通过项
│   │   │   ├── 2026-10-22-foundation-tree.txt                                                               基础版完整文件树（历史）
│   │   │   ├── 2026-10-22-foundation.md                                                                     基础版修改图、结果和限制（历史）
│   │   │   ├── 2026-10-22-frontend-tree.txt                                                                 前端接入后的完整文件树（历史）
│   │   │   ├── 2026-10-22-frontend.md                                                                       前端接入图、验证和失败（历史）
│   │   │   ├── 2026-10-22-layout-tree.txt                                                                   归档调整后的完整文件树（历史）
│   │   │   ├── 2026-10-22-layout.md                                                                         开发资料归档调整说明（历史）
│   │   │   ├── 2026-10-22-long-work-tree.txt                                                                本轮全部受维护文件与逐文件职责快照
│   │   │   ├── 2026-10-22-long-work.md                                                                      本轮修改图、参数实测、失败、证据及未通过项
│   │   │   ├── 2026-10-23-context-repair-tree.txt                                                           本轮完整文件树和逐文件职责快照
│   │   │   ├── 2026-10-23-context-repair.md                                                                 本轮修改解释图、原因、验证、真实游戏与未验证项
│   │   │   ├── 2026-10-23-game-load-tree.txt                                                                本轮完整维护文件树与逐文件职责快照
│   │   │   ├── 2026-10-23-game-load.md                                                                      本轮E盘游戏实测、性能、失败、待用户审查的建议；Agent本体未改
│   │   │   ├── 2026-10-25-fps-attempt-tree.txt                                                              本轮完整逐文件职责树快照
│   │   │   ├── 2026-10-25-fps-attempt.md                                                                    本轮解释图、原始计划、真实结果、差距与待确认方案
│   │   │   ├── 2026-10-27-check-budget-tree.txt                                                             补齐检查预算后的完整维护文件与逐文件职责树
│   │   │   ├── 2026-10-27-check-budget.md                                                                   真实成功检查循环失败、补救预算补充、误拦截边界和同分支续跑记录
│   │   │   ├── 2026-10-27-reliability-tree.txt                                                              本轮受维护完整文件树和逐文件职责快照
│   │   │   ├── 2026-10-27-reliability.md                                                                    本轮修改图、职责变化、兼容边界、实际测试与游戏重试记录
│   │   │   ├── 2026-10-28-browser-handoff-tree.txt                                                          本轮全部受维护文件及逐文件职责树快照
│   │   │   ├── 2026-10-28-browser-handoff.md                                                                本轮解释图、模块职责变化、真实模型结果、失败与验证边界
│   │   │   ├── 2026-10-28-fps-retry-tree.txt                                                                真实FPS复测后的全部维护文件和逐文件职责树快照
│   │   │   ├── 2026-10-28-fps-retry.md                                                                      冻结Agent源码的真实FPS复测、任务分配/组装、修正链、原生验收及待审建议
│   │   │   ├── 2026-11-08-handoff-baseline-tree.txt                                                         本轮完整维护文件树与逐文件职责快照
│   │   │   └── 2026-11-08-handoff-baseline.md                                                               本轮基础交接能力解释图、行为变化、真实验收及未验证范围
│   │   ├── ARCHITECTURE.md                                                                                  当前总流程、模块表、完整逐文件职责树及边界
│   │   ├── CONTRACTS.md                                                                                     统一 v1 接口与本轮新增计划/子代理/容量契约
│   │   ├── RELIABILITY_PLAN.md                                                                              已授权的通用可靠性方案与第一版实施边界，不以方案替代实测
│   │   ├── RULES.md                                                                                         实际提示、用户授权的新容量行为与保留的技术限制
│   │   └── WORKFLOW.md                                                                                      每批修改前中后的沟通和解释图约定
│   ├── fixtures/
│   │   ├── large-tactical-fps.txt                                                                           CSGO质量目标的完整FPS任务样本，保留质量与未实现项边界
│   │   └── large-visual-novel.txt                                                                           完整原始大游戏任务文本，不含旧游戏实现
│   ├── scripts/
│   │   ├── evaluate_foundation.py                                                                           隔离小文件真实本地模型冒烟及用量记录
│   │   ├── evaluate_long_work.py                                                                            真实本地参数矩阵、累计/容量边界、诱发截断续跑及原始大任务
│   │   ├── evaluate_tactical_fps.py                                                                         真实FPS大任务、被动观测和失败/用量；可选隔离工作区或同分支续跑
│   │   ├── evaluation_observer.py                                                                           仅开发侧被动SSE计时、实际用量与整机负载采样
│   │   ├── mcp_fixture.py                                                                                   隔离的真实 FastMCP 测试服务，三种传输与副作用样例
│   │   ├── verify_browser_handoff.py                                                                        隔离真实本地模型启动修复与模块交接，独立Edge操作和原始用量记录
│   │   ├── verify_capabilities.py                                                                           UI/真实模型/完整大任务，保留失败及明确反馈复测
│   │   ├── verify_context_repair.py                                                                         离线重放原失败预算；不调用模型、不修改旧现场
│   │   ├── verify_delegation_handoff.py                                                                     隔离真实三模块分工/受限工具交接，独立Edge计价和原生DOM验收
│   │   ├── verify_desktop_vision.py                                                                         隔离 Windows 窗口、真实模型看图操作和独立键鼠事件验收
│   │   ├── verify_document_inputs.py                                                                        真实模型跨目录 PDF、文件缺失、旧偏移回放和暂停界面验收
│   │   ├── verify_frontend.py                                                                                工作台交互、分支交付、草稿和附件隔离、切回运行任务、停止及可选真实模型测试
│   │   ├── verify_launcher.py                                                                               真实 Windows 启动器、错误保留、就绪与清理验证
│   │   ├── verify_long_frontend.py                                                                          真实 Edge 检查长任务参数、子记录、父子恢复（协议替身）
│   │   ├── verify_long_game.py                                                                              独立副本中的实际鼠标/键盘路线、存读档、重开、素材和缺项验收
│   │   ├── verify_long_history.py                                                                            隔离长历史性能对照，核对分支摘要、续跑请求指纹及用量口径
│   │   ├── verify_quiet_workbench.py                                                                         Edge 桌面与窄屏对照，检查 24 次读取、滚动、草稿、过程和实时输出
│   │   ├── verify_reliability.py                                                                            旧归档下一步对照及真实本地模型数据/浏览器错误恢复；独立核对结果
│   │   ├── verify_tactical_combat.py                                                                        冻结副本真实败局、Esc与点击重开、只读位置引导的原生瞄准验收；失败保留
│   │   └── verify_tactical_fps.py                                                                           冻结游戏副本的真实键鼠操作、只读状态与画面验收
│   ├── tests/
│   │   ├── test_browser_receipts.py                                                                         真实Edge错误、资源、标签/导航和重复错误回执稳定性验证
│   │   ├── test_capabilities.py                                                                             真实三种 MCP/Edge、上传、文档和二进制恢复测试
│   │   ├── test_context_budget.py                                                                            容量估算、无效归档、批次失败与交接坐标保留、恢复和依赖测试
│   │   ├── test_contract_boundary.py                                                                        依赖方向、统一数据序列化与版本测试
│   │   ├── test_desktop.py                                                                                  桌面键盘参数和 Shift 符号回归
│   │   ├── test_desktop_vision.py                                                                           画面引用、模型请求、桌面开关、动作目标、取消及重复观察回归
│   │   ├── test_document_inputs.py                                                                          只读授权、连续分页、来源纠偏和区间覆盖回归
│   │   ├── test_evaluation_harness.py                                                                       开发侧人工停止观察器回归，真实取消接口与结果落盘，不调用模型
│   │   ├── test_foundation.py                                                                               运行、分支、快照、恢复、停止与模型协议测试
│   │   ├── test_gateway.py                                                                                  本机 HTTP、增量游标、设置脱敏、停止、恢复与下载测试
│   │   ├── test_handoffs.py                                                                                  分工接口、版本、历史读取边界、同轮暂停和收到用户新消息后的恢复
│   │   ├── test_long_history.py                                                                              分支摘要、越界事件、轮内追读、工具参数隔离及证据可见性
│   │   ├── test_long_work.py                                                                                压缩保真/协议、断点、追加版本、子隔离/停止和累计用量测试
│   │   ├── test_reliability.py                                                                              确定性错误止损、换方法恢复、误拦截边界、归档与子代理交接回归
│   │   ├── test_rework_context.py                                                                            返工边界、跨轮长页引用、完整首读、旧页和历史回查
│   │   └── test_unchanged_writes.py                                                                         空写回执、计数、恢复证据和追加保护
│   └── README.md                                                                                            开发资料入口：测试、脚本、文档和实际现场的目录约定
├── src/
│   └── clearact_lite/
│       ├── context/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   ├── budget.py                                                                                    请求指纹、实报输入锚点与文字及画面的新增容量估算
│       │   ├── builder.py                                                                                    按用户轮次重建可见长页引用、画面及消息，估算请求容量
│       │   ├── compaction.py                                                                                 比较归档前后容量，保留有效原页和交接坐标，避免重复回执
│       │   └── turns.py                                                                                     识别当前用户轮次，标记早先要求，匹配用户指定文件的实读页
│       ├── core/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   ├── contracts.py                                                                                 v1 消息、图片引用、读取区间、计划、用量、增量历史、诊断与交接数据
│       │   ├── errors.py                                                                                    协议、容量与恢复冲突的显式异常
│       │   └── ports.py                                                                                     模型、存储、工具输入范围与分页上限、浏览器、MCP 和委派扩展协议
│       ├── gateway/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   ├── contracts.py                                                                                 网关请求参数校验
│       │   ├── server.py                                                                                    本机 HTTP/SSE、历史游标、桌面画面、上传/浏览器/MCP 路由与静态资源
│       │   └── service.py                                                                                   活动运行、本轮桌面状态、配置保存、上传限制及实时帧
│       ├── integrations/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   ├── browser.py                                                                                   浏览器打开/读取/操作三个统一工具及 Schema
│       │   ├── browser_diagnostics.py                                                                       被动收集原始脚本/console/资源/HTTP错误；独立文档记录与有界模型回执，无重试
│       │   ├── config.py                                                                                    三种 MCP 传输配置归一化、校验、私密值保留
│       │   └── mcp.py                                                                                       服务/工具发现与调用两个统一工具，依赖 MCPPort
│       ├── providers/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   └── openai_compatible.py                                                                         兼容 HTTP/SSE，组装临时图片输入、流式调用与原始响应
│       ├── runtime/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   ├── delegation.py                                                                                 文件计划、依赖和版本交接，同任务前次分支的授权读取和跨轮恢复
│       │   ├── reliability.py                                                                               输入失败纠偏、读取区间合并、空写与检查停滞的有界诊断
│       │   └── runner.py                                                                                     轮内增量读历史，执行前校验、分工与整合、容量续跑、停止与用量
│       ├── storage/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   ├── captures.py                                                                                  按 SHA-256 存储、去重和校验桌面画面
│       │   ├── inputs.py                                                                                    解析直接用户消息中的本地文件路径，限定本轮外部只读访问
│       │   ├── lease.py                                                                                     操作系统工作区写锁
│       │   ├── snapshots.py                                                                                 文本字节比对、写前快照、版本核对、恢复和文本尾部元信息
│       │   ├── sqlite.py                                                                                     完整事件、分支继承和区间查询，按截止点读取话题摘要
│       │   └── uploads.py                                                                                   原始附件 blob、独立工作副本、元信息及哈希
│       ├── tools/
│       │   ├── __init__.py                                                                                  clearact_lite包边界
│       │   ├── browser.py                                                                                   浏览器打开/读取/操作三个统一工具及 Schema
│       │   ├── desktop.py                                                                                   Windows 窗口枚举、取图、画面有效期和键鼠动作
│       │   ├── desktop_view.py                                                                              裁剪前台窗口、缩放、归一化坐标映射和目标核对
│       │   ├── documents.py                                                                                 按需提取 PDF/DOCX/XLSX/XLSM 内容与公式
│       │   ├── files.py                                                                                     文件读取和交付、分段追加、局部编辑及实际变化回执
│       │   ├── history.py                                                                                   按字符读取本分支、委派子分支及显式交接来源的完整原文
│       │   ├── mcp.py                                                                                       服务/工具发现与调用两个统一工具，依赖 MCPPort
│       │   ├── reading.py                                                                                   文件、文档和历史共用的连续分页、可见区间与版本摘要
│       │   ├── registry.py                                                                                  常规及临时工具注册、Schema 校验和异步资源释放
│       │   └── tasks.py                                                                                     计划/委派/断点工具和统一接口Schema，职责边界、文件所有权和交接说明
│       ├── web/
│       │   ├── app.js                                                                                        本机请求、话题与草稿、进度和实时输出、执行记录、按版本交付与恢复
│       │   ├── capabilities.js                                                                               按草稿接收上传、拖放和粘贴，管理 MCP 连接与共享浏览器
│       │   ├── conversation.js                                                                               按轮追加对话、折叠步骤、未执行与暂停提示、结果和用量
│       │   ├── index.html                                                                                   工作台、桌面控制、MCP/浏览器/附件及长任务参数控件
│       │   └── style.css                                                                                    响应式浅色/深色界面、附件和侧栏布局
│       ├── __init__.py                                                                                      clearact_lite包边界
│       ├── __main__.py                                                                                      python -m clearact_lite 入口
│       ├── application.py                                                                                   CLI/网页统一入口、本轮指定文件、桌面工具、记录、交付、分支与恢复
│       ├── bootstrap.py                                                                                     默认十五项工具、可选桌面工厂及子执行器绑定
│       ├── cli.py                                                                                           网页或 CLI 启动、执行、停止与记录展示
│       └── settings.py                                                                                      唯一配置、模型预算锚点身份、压缩与续跑设置
├── .gitignore                                                                                               排除私有配置、任务记录、测试现场和缓存
├── AGENTS.md                                                                                                开发约定及本轮用户明确授权的容量/子代理扩展
├── clearact.cmd                                                                                             双击启动工作台并打开浏览器，失败保留窗口
├── pyproject.toml                                                                                           十项运行依赖、静态资源打包、pytest/Ruff 配置
└── README.md                                                                                                安装、启动、能力用法、配置与验收入口
```

## 运行时与测试现场

```text
<所选工作区>/
├── <用户工作文件>
├── uploads/<上传ID>/<安全文件名>    可编辑工作副本
├── browser-captures/              浏览器截图
├── desktop-captures/              旧 screenshot 保存的主屏截图
├── mcp-results/                   MCP 图片/音频等文件
└── .clearact/                     私有运行数据
    ├── history.sqlite3[-wal/-shm]  完整消息、事件、分支和结果
    ├── writer.lock                工作区写锁
    ├── snapshots/<sha256>         写入前原字节
    ├── desktop/<sha256>.png       view 记录的窗口画面
    ├── uploads/blobs/<sha256>     原始上传字节
    ├── uploads/<上传ID>.json      附件元信息
    ├── browser/events.jsonl       用户和模型浏览器动作
    ├── browser/diagnostics.jsonl  原始脚本/console/资源/HTTP错误及完整stack
    └── mcp/*.stderr.log           stdio 服务诊断输出

<项目>/.clearact/
├── web-settings.json              私有模型配置
└── mcp-servers.json               私有 MCP 配置

<项目>/development/
├── records/evals/<每次独立目录>/   回归、UI、真实模型、失败、用量和截图
├── records/layout-relocation-inventory.json  历史迁移原字节清单
└── .cache/                        开发工具缓存
```

运行数据和私有配置均由 Git 忽略，不自动上传。当前能力验证与尚未通过项见 [本轮说明](changes/2026-10-22-capabilities.md)，具体接口见 [CONTRACTS.md](CONTRACTS.md)。完整大任务的失败不会通过修改文档变成通过。


2026-10-23已完成容量、归档和任务分配相关修复；具体解释图、失败与本轮验证见[修复报告](changes/2026-10-23-context-repair.md)，旧游戏测试报告保留为历史现场。

2026-10-25新增FPS大任务开发验收入口、被动测量、独立真实键鼠验证、停止脚本回归及现场；Agent运行模块、公共契约与工具集合均未改变。此次游戏未通过独立验收，父运行由开发人员人工停止；归档事实保留等建议尚未实施，见[本轮FPS说明](changes/2026-10-25-fps-attempt.md)。

2026-10-27用户已明确要求实施[可靠性计划](RELIABILITY_PLAN.md)。第一版工作事实、技术性失败止损和主子交接现已接入；[本轮报告](changes/2026-10-27-reliability.md)区分实测结果与尚未证明事项。历史成绩不归入新源码。聊天汇报保留建议与关键依据，完整图、树和验证仍归档。

成功检查的共享预算现已补齐，真实失败和续跑见[补充报告](changes/2026-10-27-check-budget.md)。

2026-10-28补齐浏览器被动原始错误与结构化主子交接，未增加审查流程；真实模型小任务、失败和复杂任务未验证范围见[本轮报告](changes/2026-10-28-browser-handoff.md)。可选接口和文件版本均为兼容增量，不自动推导任务依赖。

2026-10-28完成固定源码的真实FPS复测：Agent自行交付、六个独立子任务、原始错误修正及独立原生键鼠验收。仅开发验收入口增加可选工作区，运行模块与公共契约未改；整体CSGO质量目标未通过。任务分配/交接缺口、原始失败和完整结果见[FPS复测报告](changes/2026-10-28-fps-retry.md)。
