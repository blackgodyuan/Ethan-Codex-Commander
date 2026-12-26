# 本地核验工具

仅从安装完成的目标根目录运行。先执行 `workspace.py doctor --project .`，安装和初始化均已核实才能读取。只处理当前项目已授权、已确认归属和顺序的资料。脚本不连接客户端、不授予权限。先核对 [身份和恢复](continuity.md)，再选需要的命令。

```sh
C=.agents/skills/codex-commander/scripts/checks.py
python3 -I -B "$C" usage --project . --thread "$THREAD_ID" --role BE "$LOG"
python3 -I -B "$C" meter --project . --thread "$THREAD_ID" --start 0 "$LOG"
```

## 窗口和派单

命令末尾可按验证过的顺序提供多个完整段。每段必须以 session_meta 开始，id、cwd 匹配且无分叉。普通 JSONL 直接读取，Zstandard 帧或 .zst 使用已有的 `zstd` 命令并检查退出状态。缺少命令则降级，不会安装依赖。每个 token_count 要有同事件的顶层 `context_window.window_id`。缺失时不得拿上一窗、最近一次压缩或用量变化补造。仅有累计用量的版本仍可独立运行 meter。

- 主控用 `--role controller`，六岗用 PM、FE、BE、QA、REV、OPS。旧版 `branch` 兼容入口不享受新增额度。以核实的真实岗位为准，不依标题猜测。未指定增援身份的岗位参数按常驻处理，所以增援必须使用 `--policy` 明示 temporary。
- `--policy` 从标准输入读单一 JSON 对象。例 `{"temporary":false,"related_short":true,"estimate":9000,"reserve":4000}`。estimate 含预计阅读、输出和返工，reserve 是单独预留的交接空间。历史已锁定、已停接或关键记忆核实失败时，传 `prior_lock:true` 或 `memory_failed:true`。历史状态不明先暂停，不能把缺失当否。无法可靠压缩且需要安全接续时提供 `can_compact:false`。
- 增援默认 `{"temporary":true}`。确有提前获批的一次例外才同时提供 task 和 extension。extension 内给出同一 thread、task、reason、已批准时最后核实的单段行号 approved_line 以及 authorized、related、unfinished、memory_ok、no_confusion、prefer_compaction 六项真实布尔证据。批准须早于首次越线和压缩，例外不能解除既有锁定。多段或无法核实则人工核验，不套常驻额度。
- 压缩后须先按原始证据核验，才能在 policy 内提供 recovery 对象。填写 thread、window_id、risk 以及 identity、goal、scope、decisions、progress、evidence、next 七个布尔判断。risk 取 normal、complex、high、remote，后三者需 controller_review 为真。冲突或缺证据不得虚填。临时未知与确认无法恢复分开处理。
- 默认只读。获准写检查点时使用 `--save`，单一在任主控维护 `.commander/cursors/`。文件按实例和会话区分，不保存日志原文。只对同一文件已核验字节前缀重新算摘要，在匹配后跳过旧 JSON 解析。多段、压缩、日志替换和前缀变化退回完整核验。尾行未写完时保留原游标。游标损坏时只读全量回扫并保留现场，核对原锁定和完整历史后再按授权修复。不要用删除记录来绕过锁定。
- `handoff_pending` 锁定停接。`verify`、`verify_recovery` 先核实或恢复。`compact_pending` 先保存、停接，在安全边界处理压缩或移交。`plan_continuity` 预计余量不足。`short_only` 仅限已核实的相关短单。`current_only` 聚焦当前任务，`small`、`medium`、`prefer` 为普通容量建议。主控另有 `snapshot`、`prepare`、`continue`。结果不是派单许可，始终复查真实身份、锁定、基线、独立性和本轮授权。

## 记录用量

meter 的 start、end 是已验证日志按顺序拼接后的行号，左开右闭。默认从开头读至最后一行。每轮按项目内会话和阶段保留起止位置，尽量选在响应和累计快照均已完成的边界。优先使用区间内去重的 token_usage_record，另一口径仅用来对账。没有逐响应时才取可核实累计差。不要把起点跨未配对响应的累计差额再加一次。

对照 `coverage` 和实际证据。缺值和无法归属单列，不能算零。每次查询都核对日志完整性。累计差额无法推出响应数。普通展示只用已核实合计及缺口，不展示长日志。

`rollup --project .` 从标准输入读 root、instance、run 和 entries 数组。每行含同一 run、thread、role、stage、归属已核实的 attributed 布尔值，以及对应 meter 的 start、end、tokens、coverage。没有依据的行只填 run 和 attributed 为 false。对同会话须使用相同日志原点，重叠区间拒绝汇总。measured 是已计部分，incomplete_rows 列出缺口，roles 与 stages 是同一批数据的两种分组。分叉和子任务先核实独立来源。不得把分组或已有上游汇总再加一次。

## 角色记忆与收尾

以下命令都使用 `python3 -I -B "$C" 子命令 --project .`。除 summary 外，从标准输入读已核实的 JSON，root 和 instance 取项目 identity.json 的对应值。未核实资料不得编造。

- `memory` 预览 [岗位当前记忆](../assets/memory.md)，只由已获准的唯一写入人使用。字段 role、generation（例如 BE-003）、temporary、thread、task、goal、scope、progress、evidence、next、checked_at。文本字段用单行，按模板保留决策、链接、未验证和恢复依据。先读原文件，按变化合并完整短记录。应用时原样传回预览的 previous（首次为 null），另传 authorized、owner_verified 为真，并加 `--apply`。旧版不含目录时按需初始化。同版无变化不重写。角色切换先核实旧人停写、接收身份及旧记录已归入原任务。
- `next` 仅供收尾判断。输入 kind（resident 或 temporary）、stopped、substantive、locked、evidence_complete，有未决或未知时另标 pending 或 uncertain。增援给出 dependency，欲保留时还要提供 related、capacity、independent、environment 布尔证据与 followup、owner、until、review_at。结果只指导下一项核实，不能作为已归档或已续派回执。
- `candidate`、`receipt` 见 [归档核验](archiving.md)。`paged-receipt` 输入同 receipt，但 before 和 after 中的 active、archived 均为页数组。每页提供 cursor、next 和 ids，首个 cursor、最后一个 next 为 null。空表也传一个空页。检查真实项目筛选、取数来源和完整页链后，工具返回数量和单对象差分结论。异常时先查实时状态，不重复归档。

## 缩短工具回传

```sh
python3 -I -B "$C" summary --project . --kind tests --auto < "$LOCAL_REPORT"
```

优先使用 `--auto`，预算内的短文本直接原样返回，长结果才生成 JSON 摘要。工具链需要固定 JSON 结构时去掉该参数。输入须先脱敏。kind 取 status、identity、progress、tests、diff、file、review，按 [预算](workflow.md#首次展示预算) 组织首批文字。离线助手用 UTF-8 字节作保守近似，非实际模型 Token。优先标示异常关键词与原行号，支持 `--start 行号` 查后续内容，next_signal 指向下一批关键词。partial 表示内容未完整展示。保留原始文件和版本，核对完整测试结果、异常、越界和遗漏。关键词索引不能用作验收结论。
