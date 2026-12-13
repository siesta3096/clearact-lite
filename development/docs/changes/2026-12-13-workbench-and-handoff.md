# 验收证据交接与工作台增量刷新

上轮真实借阅台实现通过正式浏览器验收，但主任务超时。负责验收的子代理暂停后，主代理继续做了 84 次浏览器操作。工作台同时对话题读取了 233 份完整报告，在侧栏关闭时也反复创建全部记录条目。

```mermaid
flowchart TD
    A[用户提交任务] --> B[主代理调用工具并按计划委派]
    B --> C[保存父子原始事件与文件版本]
    C --> D[子代理交接有效断点、实际观察与未完成项]
    D --> E[主代理参考当前版本，只补查缺项或受修改影响的行为]
    E --> F[登记交付并报告已验证范围]
    C --> G[工作台接收事件通知]
    G --> H[从当前话题游标补读新增事件]
    H --> I[更新消息、阶段与交付]
    H --> J[暂存待显示的执行记录]
    J --> K[侧栏打开时追加记录条目]
```

## 改动范围

```text
src/clearact_lite/
├── application.py                组装有一致读取上界的父子事件更新
├── core/
│   ├── contracts.py              增量历史数据结构
│   └── ports.py                  按事件区间和类型读取的存储协议
├── gateway/server.py             增量历史 HTTP 入口及游标校验
├── runtime/
│   ├── delegation.py             摘录浏览器观察，保留暂停前证据的来源
│   └── runner.py                 收尾时复用已有证据并覆盖缺项的提示
├── storage/sqlite.py              按游标和类型读取，处理祖先分支截点
├── tools/tasks.py                 模型可见的委派与交接说明
└── web/app.js                     增量加载、断线补读、侧栏按需渲染
development/
├── scripts/verify_frontend.py     真实 Edge 的侧栏、游标、漏通知和切话题回归
├── tests/
│   ├── test_gateway.py           分叉、父子增量、读取边界及旧导出回归
│   └── test_reliability.py        暂停前证据传入父模型请求的回归
└── docs/
    ├── ARCHITECTURE.md            完整文件职责树、模块表和总流程
    ├── CONTRACTS.md               历史游标和验收观察的契约
    └── changes/2026-12-13-workbench-and-handoff.md
```

## 验证

- 完整回归 99 项通过，Ruff 和补丁检查通过。真实 Edge 的 12 项界面检查使用脚本模型，覆盖增量与侧栏、文件恢复、切话题、模拟流恢复后补读及迟到的状态快照。最后一项先复现旧状态将当前话题退回新建页，再验证修复。[项目回归](../../records/evals/2026-12-13-workbench-improvements/regression-final.xml) [最终界面结果](../../records/evals/web-ui-20261213-194201/scripted-ui.json) [迟到状态复现](../../records/evals/web-ui-20261213-194048/scripted-ui.json)
- 用相同的 233 个报告位置在 Edge 回放旧、新工作台，响应正文由 163,883,130 字节降到 2,515,469 字节，减少 98.5%。新工作台侧栏关闭时创建 0 个记录条目；打开后显示相同的 757 条记录。两个版本显示相同的 101 条消息。回放使用历史样本及测试响应。[回放记录](../../records/evals/2026-12-13-workbench-improvements/replay.json)
- 用上轮已暂停的验收子代理原始记录核对交接投影。默认上下文裁剪后仍保留 13 个不同浏览器观察的来源，可查回新增、搜索、借阅到期、库存拒绝和归还等步骤。工具调用完成本身不能替代对观察结果的判断。[证据投影](../../records/evals/2026-12-13-workbench-refresh/handoff-projection-dec13.json)

同一需求从空工作区复测，本机 Qwen 用时 317.109 秒、92 次模型调用，登记 `index.html`、`core.js` 和 `ui.js` 三个文件。独立 Edge 通过 10 项，页面异常及第三方请求均为 0。实际输入 2,384,437、输出 17,111 token。两个实施子代理都交接了断点证据引用；这轮没有另派验收子代理，也没有生成额外浏览器观察摘要。暂停后的观察摘要由上面的旧记录回放和针对性回归覆盖。[真实模型结果](../../records/evals/2026-12-13-workbench-improvements/live/summary.json) [独立验收](../../records/evals/2026-12-13-workbench-improvements/live/independent.json)

本次实际工作台收到 112 份增量响应，正文合计 1,505,965 字节。主代理执行了 42 次浏览器动作，上轮是 84 次。两次模型执行路径不同，耗时与调用次数的差异只代表这两次实测。真实运行结束后追加了仅涉及前端状态响应顺序的修复，并重跑界面与项目回归。
