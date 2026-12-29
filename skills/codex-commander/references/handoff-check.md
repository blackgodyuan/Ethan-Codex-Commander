# 主控接续与升级手册

适用于 v0.5.2 正式版。由项目负责人单独批准升级。以下命令使用占位变量，所有输入都须由责任人从原始材料核实。脚本只检查本地证据的一致性，无法鉴别屏幕前的用户、代替用户批准或证明客户端没有未提供的续段。

## 先确定停点

停止新增派单及业务写入，保留历史锁和所有任务记录。分别核对在任登记、最后一次实际落盘的阶段和实际写入状态。只读停写预览即使返回 `phase=stopped`，只要 `applied=false` 就不能据此认定已移交。紧急情况下先暂停业务，按已有权限执行停用或撤销授权并核对在途任务。停用须用户本人指令，不会清理交接或改变锁。不要为了停业务提前创建无法继续的交接。

1. 项目负责人把 `AGENTS.md`、完整 Skill、`.commander/`（含原配置、历史、锁、游标与待恢复事务）、现用安装包和校验文件保存到受保护的项目外位置。核对恢复副本，确认没有其他写入人或未知外部动作。保留授权日志原件，不外传。
2. 仅在空闲时按已批准的来源、版本和 SHA-256 核对项目外安装包。先预览，核对入口、自定义规则、文件差异与恢复点。批准升级后执行第二条。原设置 schema 1、登记和游标 schema 2 原样保留。模板不会自动改写私有历史。
3. 若已有未完成交接或事务，跳过安装写入。参见下方中断处理。

```sh
python3 -I -B "$SRC/commander.py" install --project . --init --upgrade
python3 -I -B "$SRC/commander.py" install --project . --init --upgrade --apply
D=.agents/skills/codex-commander/scripts
python3 -I -B "$D/workspace.py" doctor --project .
python3 -I -B "$D/checks.py" control --project . < "$STATUS"
```

`STATUS` 是仅含真实 root、instance 与 action=status 的本地 JSON 文件。核对版本、安装完整性、ready、revision、enabled、persistent、seats、locks、transfers、grants、operations、jobs、writes、memory_pending 和 index_pending。doctor 的 workflow 区分安装与实际工作条件。blocked 时核对 missing、errors、stale 和 step。requires_preflight 仅表示索引前置条件具备，仍需核验本人、任务与实际操作。doctor 不证明日志、客户端或接单资格。若已有控制登记、游标或配置变化，rollback 不允许激活旧程序。保留当前记录与快照，先只读诊断并制定兼容恢复方案。不得覆盖新历史或并用两套写入程序。

## 日志证据

双方只读核对本人授权范围内的完整物理段清单和最新任务。多段直接追加各段路径，不由工具访问父路径或补全目录。以下是一个双段、一个单段的调用示例。

```sh
python3 -I -B "$D/checks.py" usage --project . --thread "$OLD" --role controller --policy "$PARENT" "$CHILD" < "$OLD_POLICY"
python3 -I -B "$D/checks.py" usage --project . --thread "$NEW" --role controller --policy "$NEW_LOG" < "$NEW_POLICY"
```

- 支持旧单段、原有显式段链和受限的原生 `history_base` 结构。证据依据为本地适配规则和脱敏样例。没有客户端版本保证。仅接受缺省或明确为 1 的 format_version。首段从 ordinal 0 开始，续段首行的 ordinal 等于 history_base.end_ordinal_exclusive，thread_id 相同。全局逐条递增，物理段头占一条。end_byte_offset 从直接父段起点计算，单位是解码后完整 JSONL 字节，含换行和多字节字符。三段以上同样逐边验证，不按全链累加或压缩文件尺寸换算。可声明 offset_basis=parent_decoded_bytes 和 prefix_sha256。逐个核对父段候选、截点和前缀摘要，已有游标和登记下限同时核对。无外部摘要时只能确认所给材料内部一致。多个候选、跨项目、分叉、重复原生段、混用父链和未识别结构均暂停。
- 显式 segment_id 也必须核对已声明的全局 ordinal。首条未声明而中途出现、跳号或重复均停止。匿名多段无父链时不按输入顺序归属新锁。冲突时观察值单列，不填精确零次。同一任务使用登记、可信策略与游标的历史锁，缺项不解锁。
- token_count 仅接受事件顶层或 payload 内的 `context_window.window_id`，两处同时出现须一致。段头标识可排除矛盾，无法证明无标识事件归属。窗口转换须为顶层完成的 compacted，验证 previous_window_id、window_id、从 1 开始的 window_number 以及可用的 first_window_id。用量按同一事件的本次总量和窗口容量计算，原精度判定，历史最高和累计量单列。
- file_prefix 给出已读物理前缀的有效条数、段数和摘要。observed_compactions 是该次观察到的有效转换数。count_status 为 exact 时才用 compactions。lower_bound 表示可信下界，unknown 表示无法判断。观察到 0 次与证明 0 次分开。first_gap、gap_field 和 check_at 依次表示首处缺口、缺失字段与最新检查点。usage_verified 仅表示当前读数可用，另核对窗口链、recovery_required、action、历史锁与任务预算。未确认的 tip 不能用 file_prefix 代填。
- 如接收方持续缺事件标识，请由客户端维护方提供同一线程的原始可验证完整导出，含逐事件窗口 ID、转换、父链及最新末端。若有新格式规范，须先验证版本和唯一归属再适配。没有这样的导出时保留原人锁定及原任命，暂停正式交接。禁止修改日志、伪造七问、用累计量替代、强制压缩或自行改派。

## 只读预检

```sh
python3 -I -B "$D/checks.py" evidence --project . < "$ACTUAL"
python3 -I -B "$D/checks.py" control --project . < "$PREFLIGHT"
```

`ACTUAL` 含 root、instance 与 check=current_indexes。程序直接读取本地文件。`check=pointers` 仅比较调用者提供的材料。两者都不写入。

`PREFLIGHT` 在普通[受控请求](control.md)上使用 action=preflight，带最新 revision。按原始批准逐项组装，禁止从本文复制为真实授权。

| 材料 | 核对内容 |
| --- | --- |
| 原人和接收人 | seat=CTRL，thread、generation 为本步本人。origin、receiver 各自含 thread、generation、identity_verified、authority_verified、files、latest_verified、tip、policy。旧人已登记锁定且窗口链完整时，若缺 tip，仅旧人可提供同次核对的 file_prefix 供最小移交使用。接收人仍须有可信 tip 和容量。 |
| 同一交接 | handoff、task、version、approval、reason、boundaries、rollback、evidence、next_owner。next_owner 必须是唯一接收线程 ID。核实 authorized、identity_verified、authority_verified、receiver_authorized、inflight_checked 及空的 pending。高风险核对 high_risk、external_checked。 |
| 七项依据 | checks 分项核实 identity、goal、scope、decisions、progress、evidence、next。references 使用同名字段提供可追溯依据。接收人压缩后还须提供绑定任务、版本、代次和最新窗口的 policy.recovery，见[用量说明](tools.md)。 |
| 任务与索引 | indexes_verified 和 index，内含 authoritative 与 pointers。各项列 task、version、evidence，和实际文件、权威记录以及必查范围逐项核对。 |

读取 blockers 的阶段、责任人、证据位置、原因和补救动作。can_stop、can_receive 表示材料条件，can_yield 还须已有接收回执，can_switch 还须原人已释放。双方都可以核对流程。ready 和 resume 表示衔接阶段，execution_ready 表示当前调用人具备本步所需的材料。主控核对 executor 及 execution_blockers，释放前核实 stopped，确认前核实 readback。只有 formal_stop_ready 才建议发起正式停写，后续依次看当前 phase、ready 和 resume。maintenance 显示当前安装维护限制。预检不创建移交、游标、授权或新角色，不能替代正式步骤。

## 持久化依据

每个受管文件使用 UTF-8。正文保留历史，文末独占一行的标记代表当前结论，需以换行结束。下列模板仅展示字段。由有权维护对应记录的人确认来源、实例和唯一结论，禁止把未知值照抄为模板内容。

1. 已批准的权威原文 `.commander/runs/<记录名>.md` 以结果行结束。计算包含换行在内的整份文件 SHA-256。
2. `.commander/controller-state.md` 有且只有一个当前标记，record 为 runs 下文件名，sha256 为上一步摘要。required_indexes 列出项目自定义必查名称。权威页和设置采用并集，不能通过缩减配置去掉已列项目。
3. `.commander/overview.md`、`.commander/memory/CTRL.md` 必查。其他名称读取 `.commander/indexes/<名称>.md`，仅核对。正式接续和收尾前须准备好这些文件。项目自定义项同时列入权威页。授权维护仅在既有受管尾段追加带前缀摘要的更新记录，不改旧行。最后一个已验证的连续更新为当前值。

```text
<!-- commander-result {"instance":"<实例>","task":"<任务>","version":"<版本>","evidence":"<证据索引>"} -->
<!-- commander-current {"instance":"<实例>","task":"<任务>","version":"<版本>","evidence":"<证据索引>","record":"<记录名>.md","sha256":"<摘要>","required_indexes":[]} -->
<!-- commander-current {"instance":"<实例>","task":"<任务>","version":"<版本>","evidence":"<证据索引>"} -->
```

纯自由文本、重复权威标记、缺失文件或任务有争议时，报告错误位置，保留全文。由项目所有者核实历史与当前依据，对新增受管尾段单独审批、备份和比对。安装、交接和指针修复都不自动迁移这些文件。没有合法维护人时保持暂停，不能自行补标记、改登记或把当前索引标成历史。

## 首次建档和日常换轮

1. 安装与升级不自动补索引。先核实唯一任务、版本、验收和证据来源。旧正文有歧义、用户尚未批准、没有合格维护人时只报告差异。锁定原人不能通过日常建档扩权。已有主控锁、尚无受管尾段时，须由项目所有者依据其既有权限另行核实和建档。
2. 有资格的未锁主控按原有行政授权逐文件办理 grant、write、实际追加、回读、finish。顺序为任务记录的 result、绑定完整任务摘要的状态页、总览。这些动作均须单独核对文件范围和原文。新一轮若已有标记，保留所有旧字节。用 commander-update 行追加，包含当前记录完整字段和 previous，后者为追加前整份文件的 SHA-256。权威页不允许删除原必查项，同一任务文件不能改换任务身份。项目自定义文件只读核对。
3. 同一实例的在任未锁主控本人，确认没有在途、其他交接、活动授权及未复核操作。使用普通受控请求的身份、授权、任务版本、当前日志资格和预算，action=maintain_memory_index，seat=CTRL。evidence 必须与结果行相同。核实 owner_verified、history_verified、source_verified、inflight_checked 和空 pending。先只读预览，复核 task、version、来源摘要、原指针和唯一目标 memory/CTRL.md。
4. 经用户对本次预览单独批准后，在同一请求增加 user_request、独立的 maintenance_approval 与预览 transaction，再加 --apply。只会为缺失的主控记忆创建受管行，或在保留全文后追加指针。不能改任务、总览、状态页、其他角色记忆或业务文件。核对 verified、最新 revision 和 current_indexes，再单独办理 close 或交接预检。若再次轮换，重做全部核对和单独批准。
5. 中断后凭原批准和完整原请求预览、恢复。只有本人的日志更新时，可在 resume_proof 中仅提供新的 files、tip、latest_verified 和 policy 以重验当前资格。不得借用其他身份或跳过资格。无法证明时保留原件与事务。

## 受限更新与恢复

仅在已登记历史锁、仍为 active、正式 stop 前，由原主控本人预览 action=repair_indexes。沿用预检的项目、交接双方与范围，增加唯一 request 和 owner_verified。确认无活动授权、在途任务、写入、其他移交、未复核操作或记忆事务。

```sh
python3 -I -B "$D/checks.py" control --project . < "$INDEX_PREVIEW"
python3 -I -B "$D/checks.py" control --project . --apply < "$APPROVED_INDEX_REQUEST"
```

用户核实 plan 内的两处文件、原值、新值、权威原文、摘要及实际变更范围后，单独批准本次差异。应用请求保留原 request、approval、revision 和交接范围，增加原预览 transaction、单独的 maintenance_approval 和真实 user_request。首次执行重新核对双方已批准的有效前缀。明确末端矛盾或变更须重新预览和核对批准。仅修正存在差异的固定项。不能编辑自由文本、自定义项、任务记录、日志、身份、锁或授予业务权限。核对 verified、status 中 index_receipts 和最新修订，重新读取 current_indexes，更新 index 材料并重做预检。

如 index_pending 存在，保留事务及备份。由同一原人用原请求先预览，核对 resume、transaction 和原始批准，再恢复该次事务。第三方改动、备份异常或权威依据变化时保留双方材料，禁止自行删除事务、改号覆盖或强行继续。已提交的同一请求仅返回回执。

### 已批准的主控记忆事务中断后原人超限

仅在已存在未落账的 maintain_memory_index 事务、原人仍登记在任且未正式停写、最新完整日志可以独立证明原人真实达线或额外压缩时适用。不得为已锁主控新建事务。使用完整的原批准请求和上述 resume_proof，增加 resume_proof.overlimit 为 true，先预览并核对原交易摘要、observed_lock、verified_prefix 和 overlimit_transaction。用户单独批准此次续办后，在 resume_proof 中补充独立 approval 及对应的 transaction。外层原批准和原交易摘要不得更改。

只能完成原事务的唯一记忆指针。回读 index_receipts 的 overlimit_approval、原线程的锁和修订号。完成后原人仍然停接，不得恢复业务，另按原规则交接。证据矛盾或批准缺失时保持原事务。

## 专业岗位及候补

每个岗位预检使用当前步骤的真实请求材料，将 action 替换为 preflight。首次由原人附接收人、next_owner、下一代次、receiver_authorized、完整七问、索引和当前在途情况。QA、REV 还需 independent 和 implementers。读取 ready、formal_stop_ready 和 resume。同岗已有 stopped 且未接收的代次时，等其完成 receive 再登记同岗新身份或开始另一场同岗正式移交。其他岗位不受这一限制。五步均需最新 receiver 证明、index 及 indexes_verified。不得用新的接收人替代原指定人。释放前出现冲突必须保留停写，先恢复原有可信证据。下述一次改派只适用于主控。

## 正式五步与中断

每步先读 status 确认执行人、阶段及最新 revision。更新双方日志末端和依据，复核同一交接号、原批准、范围与实际索引。按当前 action 从标准输入传入请求，先预览，再以同一请求加 `--apply`，之后另行读取 status。失败也可能保存历史下限和锁，必须回读。replay 只用于查证，不重复执行操作。

| 顺序 | 执行者及附加条件 | 回读 |
| --- | --- | --- |
| stop | 原人。formal_stop_ready 为真，完整材料随请求提交 | stopped，唯一任命已绑定 |
| receive | 指定接收人。只读核实七项依据和实际状态 | received，未获业务写权 |
| yield | 原人。本人已核实 stopped，确认无在途写入 | released，原人释放 |
| take | 指定接收人。复核原人释放、原授权与实际索引 | confirming，仍不得调度 |
| confirm | 接收人。readback 与七问核验完成 | complete，唯一新代 active |

最终比对原席位与新席位、六岗真实 ID、历史锁、原记录、持续设置、授权和操作回执。下一项业务重新核实并取得本轮授权。不得继承业务许可、重放外部动作或自动归档。

已在中间阶段时保留原交接号，禁止重发 stop。已安装 v0.5.2 时使用本项目的只读预检。完整 v0.5.1 项目可从项目外的新版源码执行下列只读诊断，不安装覆盖。

```sh
python3 -I -B "$SRC/commander.py" preflight --project . < "$PREFLIGHT"
```

缺证时由原责任人恢复同一实例、同一线程的真实证据。只有独立核实实际资料一致、诊断通过且当前已安装版本能验证同一批证据时，才按原号继续下一步。旧版若依然不能识别日志，或正式停写后索引仍冲突，保留安全停写，等待单独审核的恢复方案。不解除 idle，不用候选程序跨版本写入，不开第二位主控。

## 主控接收人被实证锁定时的一次改派

仅适用于本版原交接已正式 stopped、未接收也未释放，原指定接收人已登记真实阈值或额外压缩锁的情况。缺少日志、末端过时、尚未证明达线或仅有历史声明时继续补证。已进入 received、released 或 confirming 时不得使用此入口。

- 由原停写主控本人以原交接材料预览 action=reassign_receiver。保持原 handoff、approval、task、version、boundaries、rollback 和原代次。previous_receiver 为原接收线程，previous_proof 包含原接收人的 thread、generation、身份及授权核验、files、latest_verified 和最新 file_prefix。重新扫描须与已登记锁相符。next_owner 和 receiver 指向新的唯一合格人，沿用待接收代次。核实新人的最新日志、七问、原始范围和实际索引。
- 读回计划并单独请用户批准，保留原 request、最新 revision，补 user_request、reassignment_approval、transaction 后再应用。仅更改原交接的唯一指定人并留存前任、原锁和批准记录，原人保持 stopped。回读 status 后由新指定人重新预检，从 receive 继续，不能重发 stop。
- 同请求重放仅查回执。不允许第二次改派、自动解锁、重新取得业务权或在未确认前使用新接收人派单。资格再次失效时维持停写并报告。
