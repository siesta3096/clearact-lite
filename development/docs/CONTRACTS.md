# 统一接口 v1

## 2026-12-27 工作台与历史

- 公共消息、工具、HTTP、事件及存储版本保持 v1。工作台根据用户消息划分轮次。每个工具请求以本轮的 `call_id` 对应回执，`executed=false` 单列为未执行。任务结束时没有回执的请求显示结果未知。工具请求数、模型调用数和已执行动作数分别统计，调用次数及用量沿用 `run.ended`。
- 当前话题继承的主线写入使用当前话题 ID 恢复，`BranchUpdates.child_changes` 的写入沿用子分支 ID。按相对路径和内容摘要查找当前匹配的交付登记。外部修改在下载或恢复时核对。
- `task.assignment.handoff_branches` 还包含同一父话题可见的同计划、同任务前次子分支。委派提示中的 `previous_child_checkpoints` 最多三条，携带 `branch_id` 和 `event_id`，原始诊断预算留在对应记录。真实新用户轮次可重新开始诊断，同轮重派延续原状态。
- 历史索引中的早先子任务保留事件、报告、交接坐标及结果和文件版本。完整工作记录仍可用 `history_read` 取回。本轮子任务保留原有即时交接。成功事实覆盖的同一条工具回执不再重复摘录，同批中的失败单独保留。
- `context.compacted` 仅在估算输入和未测字节上界均下降、且新估算不超过输入额度时写入。跨轮重建重复页引用时，每轮的首次可见读取保留原文。完整消息、工具结果、用量和历史格式不变。

## 2026-12-24 文本写入与重复页

- 文件工具可通过 `ToolResult.write` 返回 `FileWrite(path, sha256, changed)`。缺省时序列化省略。路径为工作区相对路径，哈希对应结果字节。`executed=true` 表明工具实际运行，`changed=false` 表明检查后无需写盘。该回执不能充当修复成功的新证据。工具参数和事件版本保持不变。
- `SnapshotStore.write_text` 和启用文本预览的 `write_bytes` 在已有文件字节相同时返回 `None`，不创建变更、预览或快照。新建空文件仍是变更。普通写入返回原有说明，二进制输出保持原有行为。
- `context.projected.page_references` 按 `message` 和 `original` 记录重复页与已展示原页的消息事件号。文件工具投影保留字符游标，文档工具投影保留 JSON 元数据，用 `same_page_as_message_event` 引用上文。工具原始回执、完整消息、诊断附注和历史取回均保留。
- `read_batch_chars` 记录当前请求末尾新展示的长页字符数。可选 `read_focus=true` 表示下次决策附有一条临时提醒。通过 `transient_tail_hash` 计入容量并兼容后续前缀实报估算，不写入用户历史。旧日志没有这些字段也可读取。

## 2026-12-24 返工与原页回查

- `run.configuration.workspace` 记录当前工作区绝对路径。打开历史副本时，投影使用当前根目录，保留原始消息。旧事件可缺省该字段。
- `context.projected.user_event_id` 指向本次直接用户消息，缺省历史无此字段。`input_boundary_event_id` 指向最近一次带明确文件的用户消息，未指定文件时可为 null。后续轮次能复用已读正文，实际读权限仍由当轮 `ExecutionContext.input_files` 决定。
- `context.compacted.retained_input_page_ids` 为保留的输入正文消息事件号。与已有 `retained_message_ids` 一起记录，后者仍负责整组工具事务的还原。未保留的输入正文可用 `history_read` 按消息号读取。索引只展示最近十二条省略页的坐标，原始历史仍可分页查询。
- `reliability.resumed.source` 可为 `user_inputs` 或 `user_turn`。显式新轮次保留未解决的失败签名，重新计时从再次触发诊断开始。同一轮的容量续跑与子任务不触发此重置。HTTP 请求结构、工具参数、用量口径与存储版本不变。

## 2026-12-22 指定文件与读取进度

- `Application.run` 只从用户本轮原始输入提取本机绝对路径，附加本轮附件的工作路径。旧消息、工具结果和模型写入的任务描述均不能扩大范围。`run.configuration.input_files` 记录本轮输入路径。子执行器继承同一份路径清单，仍受分配工具集合限制。下一轮重新构造该清单。
- `ExecutionContext.input_files` 默认空元组，`tool_result_chars` 默认 6000。只有 `file_read` 和 `document_read` 可使用外部只读例外。其他工作区工具沿用原路径检查。工作台、CLI 和 HTTP 的任务提交格式不变。
- `ToolResult.read_span` 为可选 `ReadSpan(source, version, start, end)`。无分页时序列化省略。事件里的版本为所读文本的 SHA-256，区间为零基左闭右开字符坐标。文档来源区分文件、PDF 页和工作表，历史来源区分分支和事件。模型只收到页内容和游标。
- `document_read` 的 JSON 保留 path、characters、offset、text，新增 next_offset 和 eof。与文本和历史相同，limit 为期望的最大字符数，返回值还须容纳头部与转义字符。下一段从 next_offset 开始，末尾为 null。已分页正文在请求投影时保持完整，运行时可另附工具回执和诊断。
- `RecoveryState.observations` 按来源和版本合并已返回区间，单个来源最多保留 64 个不连续段。压缩索引不复制区间数组。只要有未读字符就允许继续推进。已覆盖区域的重复操作沿用不变观察预算。失败读取更改有效 offset 或 limit 仍按同一文件与页签比较。
- 指定输入未读成功时，拦下列目录和读取未指定文件的请求，记录 `reliability.blocked`，reason 为 `unresolved_input`。同轮其他指定文件仍可读取。更正原输入读法成功后清除对应错误。若仍持续偏离，保留 `stopped` 和断点，`reliability.paused.input_name` 供工作台显示原因。提示来自运行时，未写成模型回复。

## 2026-12-22 桌面任务与图像回执

- `Application.run(..., desktop: bool | None = None)` 和 `POST /api/runs` 新增可选字段 `desktop`。HTTP 只接受布尔值或 null。未提供或为 null 时沿用 `CLEARACT_DESKTOP=1` 的启动默认值。工作台每次显式传布尔值，默认 false。缺少 Windows 桌面依赖时显式开启返回参数错误，不创建空话题。
- `GET /api/state` 增加 `desktop_available`、`desktop_default`、`desktop_active`。最后一项表示本轮已启用该工具。每轮新建实例，沿用工具表和子任务显式工具选择。成功、失败或停止后释放。实际值记在 `run.configuration.desktop`。
- `desktop_action.view` 需要前台 `window_id`。截取主屏上的可见客户区，最长边缩至 1280 像素以内。回执含 `window_id`、`frame_id`、`image_size`、`coordinates`。图片使用私有 PNG 和 `ImageReference(sha256, width, height)`。旧 `screenshot` 继续只回传主屏文件路径。
- `move/click/double_click/right_click/scroll/drag` 使用最近画面的 `frame_id` 和左上角为原点、横纵轴各为 0 到 1000 的整数 `x,y`。坐标映射到原始窗口区域。滚轮 `amount` 是正负 1 至 20 格，正值向上。拖拽需要 `end_x,end_y`。同一帧仅供本分支一次指针动作，新的取图、聚焦、键盘或指针操作会替换或消耗它。窗口不匹配、区域变化或目标被其他窗口覆盖会报错。首次 view 前的旧 `move/click` 仍可使用主屏像素。
- `ToolResult.image` 与 `Message.image` 为可选引用，缺省时序列化省略，保留 v1 历史兼容性。只有 tool 角色可附图。SQLite、SSE 和记录下载保存引用，模型请求只选末尾工具批次的最新一张。OpenAI 兼容适配器在整批工具回执后临时附加一条含图片来源说明和 `image_url` 的 user 消息，历史中不新增用户任务。服务拒绝图片请求或本地文件校验失败会显式报错。
- `context.projected.estimated_image_tokens` 为视觉输入预留估算值，按长宽各向上取整到 16 像素格后相乘并加 256。它不计入实报 usage。比较同一窗口的重复视觉观察时使用图片哈希，诊断解除也按相同口径处理。
- `Application.desktop_image(branch_id, event_id)` 和 `GET /api/branches/{branch_id}/captures/{event_id}` 只接受可见的 `tool.returned` 事件号。接口校验摘要并返回禁止缓存的 `image/png`，不接受任意文件名。历史视图按需加载。

## 2026-12-03 浏览器重复证据

RecoveryState 的观察 result_hash 用于技术止损。浏览器读取和求值回执计算时忽略诊断的文档编号与错误事件坐标，断点解除诊断使用同一口径。原始回执、工具接口和公开事件结构保持 v1；旧观察摘要可读取，下一次浏览器观察按现行口径比较。

## Windows 桌面键盘

`desktop_action` 的 `press` 和 `type` 要求显式提供当前前台窗口的 `window_id`。`type` 支持 Unicode 文本，键盘回执的 `accepted_events` 是 Windows 接受的输入事件数，应用处理结果需独立确认。窗口不匹配或 Windows 未接受完整事件时返回工具错误。

## 2026-11-08 子代理基础交接能力

- `PlannedTask.tools`只选择执行工具；省略或null仍提供默认文件/文档工具，空数组不提供可选执行工具。`history_read`和`task_checkpoint`作为基础交接能力始终加入，包括显式工具清单未列出它们的情况。旧计划和既有字段保持可读；这是显式清单语义的兼容扩展，不新增数据结构或工具。
- `task.assignment.effective_tools`新增可选字符串数组，记录实际交给子Runner的工具名，与模型写的`task.tools`分别保留。旧记录缺字段时不能倒推为当前工具集合；只在新委派时按新语义计算。
- 历史读取仍限本分支、自己委派的子分支及明确交接的来源分支；基础能力可用不扩大分支访问范围。文件写入仍限已分配路径，未选的浏览器/MCP/文件工具不自动加入。
- 交接继续使用既有TaskHandoff、InterfaceContract、HandoffFile和原文坐标，模型决定是否声明接口或补读全文。不强制填表、自动委派、额外调用模型、执行检查或重放任务。计划说明建议明确共享入口整合负责人；不硬性禁止多个增量修改同一文件。

## 2026-10-28 浏览器原始证据与结构化交接

- 保持 `schema_version=1` 和既有 Application/Port/ToolResult 签名。新增公共 DTO 统一在 `core/contracts.py`：BrowserDiagnostic、BrowserPageState、InterfaceContract、HandoffFile、TaskHandoff；不把 Playwright 类型传到上层。
- 浏览器状态新增 `diagnostics`，包含 session_id/document_id、document_ready_state、navigation_status、errors 和 earlier_errors_omitted。`ready=true`只表示会话已打开；DOMContentLoaded/load 不表示业务已成功。主文档导航开始时清空当前文档错误，跨标签分别保留；旧事件不删除。
- 页面创建时被动监听 pageerror、console error、requestfailed、HTTP >=400，保存 `browser.diagnostic` 和 `.clearact/browser/diagnostics.jsonl`。完整消息/stack留原记录，回执每条message最多600字、不携带完整stack、最多8条；内存最多64种当前文档错误。重复错误继续记录全部发生次数，但回执保留首次引用，避免事件编号变化伪装成进展。历史索引最多保留4条观察，明确不是当前页面健康判定。
- BrowserDiagnostic 提供原始 event_id、session/document/sequence、类型、URL、HTTP状态、资源类型和原生console位置（行列为零基），pageerror保留原生stack。结构化URL去掉查询、fragment及userinfo；错误正文和stack保留原文，不承诺全文脱敏。用户手动操作没有所属分支时仅写JSONL。工具异常仍返回原异常，额外附上已捕获diagnostics，无自动检查、注入错误监听、重载或重试。
- `task_plan.contracts=[]` 可选，单条InterfaceContract为 `name/provider_task/signature/consumers=[]/invariants=""`。名称唯一、提供者和消费者引用有效任务ID；不插入依赖、不自动调度。旧interfaces文本与旧计划保持有效。
- `task_checkpoint.interfaces` 使用同一InterfaceContract结构；子任务只能声明自身为提供者。`unresolved` 可选字符串数组。全部保留模型来源和verified=false。交接取本分支最近显式interfaces和unresolved；后续普通/运行时断点不抹掉它们，显式空数组可清除。每项来源断点分别记录坐标；计划回退明确标为interface_source=plan，不能称为实际验证接口。
- `task.handoff` 保存完整TaskHandoff：任务/分支、完整报告run.ended坐标、接口来源、未完成项、断点及存在的证据坐标。此处证据ID有效只表示事件存在，不表示证明成立。compact view把未完成项限制到850字、接口约1300字（单签名400、约束200），证据最多12个，截断标记context_excerpt。报告保留头1000/尾500字，完整原文仍可history_read。父回执保留result/files/working_state等旧键。
- HandoffFile 描述分配文件的最终存在性/字节/哈希，并增加before_sha256/changed；该哈希差异不证明语义正确，不覆盖命令/MCP的全部外部副作用。后续任务接收的文件另附current_sha256/matches_handoff，版本不符即旧报告可能过时。
- 依赖交接保留dependency_handoffs；共享分配文件或contracts消费者另外收到related_handoffs，标明basis，不改变任务依赖和完成状态。每个任务使用当前计划的最近一次结果，避免以旧成功掩盖后续失败。当前版本哈希在交接时读取一次，不添加模型调用或文件轮询。
- `task.assignment.handoff_branches` 明确授予本次交接来源分支的只读history_read访问，覆盖完整报告/stack取回；不允许任意兄弟或父分支读取。主代理本来已有委派子分支访问。历史索引保留交接及原文坐标，前端给新事件提供中文标签；旧历史无这些字段时仍可读取。

## 2026-10-27 可靠性兼容增量

- 后续检查预算补充：RecoveryState增加默认空observations和started_event_id=0；context_view只向模型投影重复观察，完整计数仍持久化。Settings/SettingsRequest新增unchanged_result_limit=4、最小2。blocked_rounds兼容字段同时计入不变观察后的无进展诊断；并非所有计入项都表示实际动作被阻止。语义见[补充说明](changes/2026-10-27-check-budget.md)。

- `ToolResult.error_kind="unknown"`为可选增量，错误类别validation/deterministic/transient/unknown/blocked不等于副作用结论。`tool.started/returned.executed=false`明确本次没有执行。原ToolResult(content,is_error)和HTTP输入保留兼容，schema_version仍为1。
- `core.ToolFact`统一成功调用的有界参数、结果摘录、call_event_id/result_event_id/branch_id和truncated；归档和父子交接复用。截断事实不代替原文，可用history_read取回。
- `core.RecoveryState`统一started_at、失败签名/内容版本/错误/原文坐标、blocked_rounds、输出预算及估算标志、paused/reason。`reliability.updated`持久化完整状态；diagnosing/blocked/paused/resolved/resumed记录状态转换。不新增数据库表或另一套HTTP运行结果。
- `RunResult.status=stopped`且error以`Recovery paused:`开头表示有界补救暂停；区别于用户取消。子任务此状态交回主代理，用户取消仍向上传递。新用户轮次可打开新预算，自动容量续跑及同计划子任务重开保留预算。
- `Settings`和`SettingsRequest`共用默认repeated_failure_limit=2、recovery_blocked_rounds=2、recovery_timeout_seconds=600、recovery_output_tokens=32768。已有保存设置缺字段时使用默认值。前端保留这些设置，尚无专用控件。
- `task_checkpoint`保留state/next_steps必填，新增可选problem/changed_method/success_criterion/resolved/evidence_event_ids。恢复声明只接受问题后、当前断点前的成功执行回执引用；这是模型证据声明，不是独立验收。未知模型输出使用UTF-8字节上界并标估算，RunResult.usage仍保留null。
- `agent.finished.working_state`增加同一成功事实、RecoveryState、最近断点和完整报告坐标。父子工具签名、Application公开方法及ModelProvider不改变；Runner.run仅增加内部可选allow_recovery_resume参数。

以下各日期条目反映当时实现，当前对无变化失败的有界处理以本节及RULES为准。

## 2026-10-23 容量与工作状态修复

- `core.TextRange` 统一文件与历史的字符分页结果。`file_read/history_read` 保留旧参数和结果开头 `characters/offset`，增加 `next_offset/eof`，到末尾或越界时返回 `next_offset=null; eof=true`。坐标仍是字符数，非行号或UTF-8字节数；不自动读取下一页、不拦截重复调用。

- `core.RequestFootprint` 保存 `model_key/tools_hash/message_hashes`。`context.projected.request_footprint` 与 `model.returned.context_event_id/response_message_hash` 关联一次请求和实报用量；哈希不包含密钥，历史记录不修改。
- `context.budget` 优先使用同模型、同工具定义、同完整消息前缀的服务实报输入，加新增消息的保守界限及余量；首个新增 assistant 可用对应实报输出估算。没有匹配或用量未知时使用字节保守界限，未知不填零。一次容量续跑提示消失时保留其已测成本。
- `ContextBuilder` 末尾新增可选 `model_key=""`，旧构造调用兼容。`Settings.tokenizer_key` 是兼容锚点，不是精确 tokenizer。
- `context.compacted` 增加 `index_as_of/retained_message_ids/target_reached/working_set_preserved`。保留最近完整事务和最近成功写入所属完整事务；索引固定到归档时点，同一分支显式文件恢复使索引刷新到恢复事件。没有归档时也向该分支下次请求提供恢复事实；跨子分支恢复对父上下文同步尚未验证。60% 为软目标，必要内容超出总窗口仍停止。
- 文件写入/恢复事件新增可选 `bytes/text_tail`，文本尾部最多1200字；删除恢复的值为 null。完整正文继续在原始消息和快照中保存。
- `PlannedTask.deliverable` 可选，默认空字符串，旧计划可读。`task.assignment` 保存子代理实际分配；子请求增加依赖任务的短报告和文件坐标。计划及子结果增加 `ready_task_ids`，子结果增加 `pending_task_ids/deliverable`；不代表验收通过，不自动执行下一项。
- `file_list` 接受工作区绝对根目录和 `.`；已有工作区及记录目录保护不变。`ModelProvider`、Application 和 HTTP v1 签名未改变，schema_version 仍为 1。

## 2026-10-22 长任务扩展

以下增量保留既有调用兼容性，schema_version 仍为 1；容量估算与工作状态以本页2026-10-23修复说明为准。

- core 新增 PlannedFile / PlannedTask / TaskPlan；文件职责、任务依赖和共享接口使用同一数据定义。ports 新增 DelegationPort.plan/execute。
- 工具共十五项，新增 file_edit、task_plan、agent_task、task_checkpoint。history_read 新增可选 branch_id（仅自己的已委派子代理）；省略 event_id 可分页列事件目录。读取 assistant 工具调用时返回完整参数 JSON。
- file_edit.append 要求 expected_bytes（UTF-8 字节），可选 expected_sha256；replace 要求 old_text 唯一匹配，每次完整写入先做快照。参数不匹配返回错误，不自动重放。
- task_plan 校验 ID、路径及依赖无环；模型决定执行顺序。PlannedTask 新增可选 tools，null 使用默认文件/文档/历史/断点工具，模型可显式指定其他已注册工具。子代理接收完整项目文件职责表，避免复制其他任务的实现。agent_task 当前串行、单层，文件写工具只写分配路径；不是操作系统沙箱。
- 父 RunResult 的 model_calls/usage 包含子代理；任一调用未知则相应用量保持 null。子代理有独立完整历史，父消息只接收短报告、文件元信息和分支坐标。
- Application.branches 隐藏子代理话题；Application.report 新增 children/child_changes，后者保留原 branch_id，页面在原分支上显式恢复。记录下载路由不变。
- Settings / SettingsRequest 新增 auto_compact、compact_threshold、compact_target、auto_continue，默认 true/.9/.6/true。触发占用率 =（保守输入估算 + 输出预留）/ 配置容量；累计 usage 不参与。压缩只归档闭合事务，用户原文不删除；仍用全分支原始消息校验工具 ID 唯一。
- 新事件：context.compacted（截止坐标、前后估算和固定用户消息），capacity.continuation（输出到限后的容量续跑指令），task.plan/checkpoint（模型计划及工作状态），agent.identity/started/progress/finished（父子关系、进度与结果）。
- 历史索引与原 system 合并为请求开头的一条 system，兼容本地模板。索引是事实摘录和坐标，不保证语义完整；原始 system 和原始历史不改写。
- 容量续跑重新请求已加载模型，不执行半截参数，不自动重放已完成动作。普通工具/服务/验收错误不触发此续跑；受原整轮超时和用户停止控制。

## 单一入口与依赖方向

命令行和本地网关只调用 `Application`；`bootstrap.py` 是唯一默认装配点。`core` 不依赖任何具体执行器、模型 SDK、存储或界面。`Settings` 是唯一运行配置结构，HTTP 输入在网关边界校验并转换一次。

| Application 方法 | 输入 | 输出与约束 |
| --- | --- | --- |
| `await run(prompt, branch_id=None, on_event=None, on_delta=None, attachment_ids=None)` | 文本、可选分支、观察者及上传 ID | `RunResult`；新参数在末尾且可选，旧调用保持有效 |
| `stop()` | 无 | bool；取消当前任务，不自动重试工具 |
| `events(branch_id)` | 分支 ID | 该分支可见的完整 `Event` 列表，含祖先截至分叉点的历史 |
| `fork(branch_id=None, at_event=None)` | 可选父分支、可选事件 ID | 无父分支时创建空分支；拒绝在未闭合工具事务处分叉；不改变文件 |
| `branches()` | 无 | `BranchInfo` 列表；从已有事件派生标题与状态，无数据库结构变更 |
| `artifact(branch_id, event_id)` | 登记交付事件 ID | 文件名和原始字节；拒绝下载未登记或内容已变的文件 |
| `restore(branch_id, change_event)` | `file.written` 事件 ID | 显式恢复单文件；内容冲突则拒绝；保留旧历史 |
| `report(branch_id)` | 分支 ID | 版本化字典：运行结果、登记产物和全部事件 |
| `branch_updates(branch_id, after_event)` | 分支 ID、上一次返回的游标，首读用 0 | `BranchUpdates`：当前分支可见事件及所委派子代理的文件写入和恢复 |
| `upload(name, content)` | 文件名、原始 bytes | 附件元信息；保存原始 blob、工作副本和哈希，运行中拒绝 |
| `await browser_state/control/image(...)` | 控制参数及可选分支 | 状态、操作结果或 JPEG；与模型共享 BrowserPort，手动动作留痕 |
| `mcp_status()` / `await mcp_connect(...)` | 可选服务名和断开标志 | 脱敏配置、连接状态；不改变运行策略 |
| `await configure_mcp(servers)` | 服务配置映射 | 空闲时替换；旧会话先关闭 |
| `reconfigure(settings, provider)` | 新配置、模型适配器 | 同工作区空闲时更新，保留 MCP/浏览器会话 |
| `await aclose()` | 无 | 同一事件循环关闭浏览器、MCP 和存储；运行未结束时拒绝 |
| `close()` | 无 | 无活动异步资源时兼容原同步关闭；资源已启动则要求使用 aclose |

观察者异常会记录为 `observer.failed`，不会导致工具重放。文本 delta 实时通知，不逐 token 写 SQLite；完整返回存档，正常停止或异常时保存已收集部分。强制结束进程可能丢失尚未落盘的流式片段。

## 公共数据

定义统一位于 `core/contracts.py`，不得在 UI、工具或模型适配器中复制定义。

| 数据 | 含义 |
| --- | --- |
| `Message` | role、正文、工具调用及关联 ID、可选 reasoning_content；原始记录保留 |
| `ToolCall` | id、工具名、JSON 对象参数 |
| `ToolSpec` | name、description、JSON Schema parameters |
| `ToolResult` | content、is_error；所有工具返回同一结构 |
| `ModelReply` | assistant 消息、finish_reason、Usage、原始响应 |
| `Usage` | input_tokens/output_tokens；未上报为 null |
| `Event` | id、branch_id、kind、payload、UTC created_at、schema_version |
| `BranchUpdates` | branch_id、cursor、events、child_changes、schema_version。两个事件数组分别按全局事件 ID 升序排列 |
| `RunResult` | 分支、运行状态、回答、调用次数、用量、耗时、错误和 schema_version |
| `BranchInfo` | id、parent_id、title、status、updated_at；任务列表使用，不改变消息契约 |

## 工作台历史游标

`GET /api/branches/{branch_id}/updates?after_event=0` 返回 `BranchUpdates`。同一话题下次用返回的 `cursor`，切换话题后从 0 开始。祖先事件遵守分叉时的截点。子代理的文件变更保留原分支 ID，便于按来源恢复。

存储端口 `EventStore.events` 增加可选的排他下界 `after_event`、包含式上界 `through_event` 和类型过滤 `kinds`。一次报告更新用 `EventStore.latest_event_id()` 固定读取上界，回给客户端的游标最多推进到本次已返回的最大事件 ID。SSE 通知丢失时，工作台依照已读游标补读。完整导出由 `GET /api/branches/{branch_id}` 提供。

## 验收证据交接

`agent_task` 的 `working_state` 可包含 `browser_observations`。每项带子代理历史中的工具返回 `event_id`、页面标识和实际观察。短表达式可内联，长表达式通过 `call_event_id` 查阅。摘要只取子代理最后一次文件变更后的不同求值回执，具体测试范围与原始结果以子分支记录为准。自动暂停继续提供最新断点；证据引用来自最近一次带证据字段的断点，显式空列表可以清空引用。
| `PlannedFile / PlannedTask / TaskPlan` | 文件职责、任务依赖、共享接口、可选tools和deliverable；模型保存的统一计划 |
| `RequestFootprint` | model_key、tools_hash、message_hashes；用于匹配实报输入锚点，不是tokenizer |
| `TextRange` | total_characters、offset、next_offset、eof、text，文件、文档和历史的分页结果 |
| `ReadSpan` | source、version、start、end，模型实际可见的正文区间 |

`finished` 表示模型以正常结束标记结束；其他状态为 `stopped`、`failed`、`context_limit`、`output_limit`。文件登记和任务验收不使用这一状态混合表示。

每次 assistant 工具调用之后必须有对应 tool 消息；ID 非空且在分支消息中唯一。完整事务验证通过后才执行工具。参数错误、未知工具和工具异常以错误结果回传模型，由模型决定下一步；运行时不追加补救提示或自动重发。

## 扩展接口

| Port | 实现约定 |
| --- | --- |
| `ModelProvider.complete(messages, tools, on_delta)` | 异步返回 `ModelReply`；供应商字段只在适配器内转换 |
| `Tool.execute(arguments, context)` | 异步返回 `ToolResult`，工具自带 `ToolSpec`；注册时检查 Schema，调用时校验参数 |
| `EventStore` | append/events/fork/close；保持历史顺序和分叉截点 |
| `SnapshotStore` | write_text/write_bytes/restore；写入前保存原始字节和预览证据；二进制预览仅显示大小变化 |
| `ToolContext` | workspace、branch_id、store、snapshots、emit、input_files、tool_result_chars |
| `AsyncResource` | is_open/aclose；同一事件循环显式释放资源 |
| `BrowserPort` | state/control/screenshot；页面和工具共享一个实例，不暴露 Playwright 类型给上层 |
| `MCPPort` | overview/connect/list_tools/call/disconnect/configure；SDK 类型留在 integrations 中 |

新增工具只需实现 `Tool` 并在装配点注册，不改 Runner。当前十五项：`file_list`、`file_read`、`file_write`、`file_edit`、`document_read`、`history_read`、`artifact_register`、`task_plan`、`agent_task`、`task_checkpoint`、`browser_open`、`browser_read`、`browser_action`、`mcp_list_tools`、`mcp_call_tool`。远端 MCP Schema 不展开成每次请求的固定工具集合，而由 mcp_list_tools 按需分页获取，mcp_call_tool 在边缘校验并转换为统一 ToolResult。

附件没有另造一套 Message：`attachment.linked` 保存原始输入和文件元信息，现有 user 消息附加简短路径引用。模型按需读取，完整文件不自动塞入上下文。HTTP 用 Pydantic DTO，内部仍使用既有契约；MCP 配置归一化在 integrations/config.py。模型/工具消息、事件和 RunResult 的 schema_version 仍为 1。

## 事件、兼容和恢复

- 当前 schema_version 为 1。数据库版本不匹配时明确拒绝打开，不静默转换或清理数据。
- 同一主版本优先增加有默认值的可选字段。删除字段、改名、改变语义或签名时，必须显式升级契约，提供迁移或适配并更新契约测试。
- `kind` 是可扩展字符串，消费者遇到未知事件应忽略其展示，保留原始事件。现有公共事件见下表。
- 公共接口集中只能减少接口漂移，不能保证将来永远不用升级。HTTP v1 接口见下表；事件与运行结果复用 core 的序列化结构。
- 进程崩溃留下未闭合工具事务时，不自动重放；续聊会拒绝不完整消息，可显式从事务前的完整事件点分支。当前没有崩溃后自动恢复界面。

| 事件族 | 用途 |
| --- | --- |
| `run.configuration/started/ended` | 非密钥配置、运行开始/结果 |
| `message` | 完整原始消息，模型请求从这些消息投影 |
| `context.projected` | 估算值、投影字节数、被摘录工具结果的原文事件坐标 |
| `model.started/returned/partial/invalid_response/interrupted_response` | 调用次数、上报用量、原始响应和失败片段 |
| `tool.started/returned/exception` | 实际工具名称、参数、结果及错误 |
| `file.write_prepared/written` | 写入前的原始内容哈希、预览和写入后哈希 |
| `file.restore_prepared/restored` | 显式恢复的准备与结果 |
| `artifact.registered` | 文件存在性、大小和哈希；不代表内容验收 |
| `observer.failed` | 展示消费者异常，与执行错误分开 |
| `attachment.linked` | 原始用户 prompt、附件 ID/名称/工作区路径/大小/类型/哈希 |
| `browser.action/manual` | 模型或用户实际操作与结果；所有浏览器动作另有 JSONL 审计 |
| `mcp.response` | 服务名、工具名、SDK 原始结果；图片/音频另存文件，完整结果不丢弃 |

网页从真实事件展示阶段、工具结果和修改预览，通过 SSE 接收实时事件与正文 delta。完整消息、原始模型响应和 diff 可从下载记录读取。模型的私有推理字段只保留在原始记录，不作为阶段文案展示。

## 本地 HTTP v1

| 路由 | 用途 |
| --- | --- |
| `GET /api/state` | 脱敏模型配置、工作区、分支和活动运行 |
| `POST /api/settings` | 保存模型与工作区设置；空闲时生效；密钥不回显 |
| `POST /api/model/probe` | 测试已保存接口的 `/models`；不触发生成 |
| `POST /api/runs` | 接受任务，返回 202 和分支 ID |
| `POST /api/uploads` | multipart 单文件上传，201 返回元信息；任务引用 attachment_ids |
| `GET /api/browser/state` | 共享会话状态，不主动打开浏览器 |
| `POST /api/browser/action` | arguments 使用 browser_action 相同 Schema，可选 branch_id 记录手动操作 |
| `GET /api/browser/image` | 共享页面实时 JPEG；预览用，不自动发给模型 |
| `GET/POST /api/mcp` | 获取脱敏配置或保存 servers 映射 |
| `POST /api/mcp/{server}/connect` | 显式连接/重连；disconnect=true 断开 |
| `POST /api/stop` | 停止并等待当前任务记录完成 |
| `GET /api/branches/{id}` | 下载该分支的完整报告 |
| `POST /api/branches/{id}/fork` | 从完整事务边界创建分支 |
| `POST /api/branches/{id}/restore` | 通过已有 Application 显式恢复文件 |
| `GET /api/branches/{id}/files/{event}` | 下载已登记且哈希仍一致的文件 |
| `GET /api/stream?after={sequence}` | SSE 短期实时帧；重连支持 Last-Event-ID |

SSE 帧为 `{sequence, kind, payload}`；kind 为 event/delta/state/error/browser。event.payload 复用 `Event`，delta 为分支 ID 与文本，browser 用于刷新共享会话状态。内存帧环只保存最近 1000 帧，数据库才是完整持久历史；断线或刷新后从报告重新加载。正文 delta 不逐 token 写数据库，沿用执行器的完整返回/正常中断记录方式。

变更请求携带页面的 `X-ClearAct-Token`；网关只监听 127.0.0.1，拒绝跨源请求，未配置 CORS。输入校验错误不回显请求体或密钥。运行中拒绝设置、工作区切换、分支创建、文件恢复、上传和 MCP 配置变更；停止及手动浏览器操作可用。MCP env/headers 从响应排除，编辑时 null 保留已有值，{} 清除。
