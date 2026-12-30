# 受控操作与签收

本地程序只维护本项目的控制登记，不访问外部 API、客户端会话或业务系统。只在程序返回本次已落盘、回读一致且无重放的许可后，由已获授权的责任人执行对应动作。预览、blocked、replay、结果未知和写入异常均不能触发实际操作。权限、操作者身份、最新任务、原始证据和回执真实性由使用方核对，工具检查已提供材料是否完整、一致，不能替操作者确认事实。

## 首次建档的执行人

`control action=bootstrap_indexes` 为[项目所有者单独维护](handoff-check.md#项目所有者首次建档)。仅在已锁原人仍在任且未正式停写时使用。它不接受岗位、候选人或普通 grant 作为授权。历史建档回执见 `status.index_receipts`。回复 eligible=false，不改变调度权。

## 调用与版本

普通常驻的 Desktop 本地工作可使用[次数证明及单文件回读](handoff-check.md#按会话和压缩次数接续)，按该节替代下文的 files、tip、精确用量与容量预算，并在每次使用授权时复核双方。身份、授权、范围、真实登记、验收及外部操作要求继续适用。

在已核实的安装项目根执行。以下命令从标准输入读取一个 JSON 对象。普通诊断不加 --apply。

```sh
C=.agents/skills/codex-commander/scripts/checks.py
python3 -I -B "$C" control --project . < "$REQUEST"
python3 -I -B "$C" evidence --project . < "$REVIEW"
```

- 每次携带 identity.json 中的 root、instance。action=status 仅查看在任、授权、候选、在途任务及事务。所有变更先预览，获得原始授权后用同一请求加 --apply。带唯一 request、最新 revision、approval 依据索引、authorized、identity_verified。相同请求只回查进度。版本冲突先重读，禁止自动换号重试。
- 新登记 schema 为 2。v0.5.0-rc.1 的 schema 1 只读。v0.5.2-rc.1 和 v0.5.2-rc.2 已使用 schema 2，无需重复迁移。先在旧版核清原在任、历史锁、代次、停写和所有回执，保留恢复点。获准后用 action=upgrade_registry，另带 user_request、authority_verified、history_verified、evidence。核对预览中的 legacy_digest 再应用，旧签收只保留历史，不补造新回执。旧版无机器登记时按原始资料逐个核对 register。
- 业务请求另附 seat、thread、generation、authority_verified、task、version。资格材料还含 files 授权文件列表、tip、latest_verified、identity_verified、authority_verified、policy。tip 来自 usage，须独立核实客户端末段。policy 含非负 estimate 和正 reserve，详见[工具说明](tools.md)。小单填 size=small，中单填 medium。恢复还须在 recovery 中绑定 task、version、generation。增援例外另附有效期核实 valid_now 和 approval。失败也可能保留历史下限或锁并更新 revision。
- mode 使用 user_request、enabled 明确启停。settings.json 的 persistent_mode 默认关闭。停用撤销授权，未完成的工作仍在。register 提供 role、正整数 number、history_verified、locked。常驻 seat 为岗位码，增援用 岗位:唯一标识，另带 temporary 和原 task。登记不是创建会话。

## 接续

沿用同一 handoff、task、version、approval。接收者尚无业务写权。主控正式 stop 前按[升级与预检手册](handoff-check.md)执行 preflight。主控五步均须附 origin 和 receiver、七问依据、实际索引与原承诺范围。专业角色含候补在 stop 起的每一步都须在 receiver 附接收者最新资格材料和代次。stop 同时提供 receive 所需的授权、独立性和七问材料，绑定唯一 next_owner 和代次，程序在目录锁内复查。不能证明可用则保持停接或无写入者，不自动建队、归档或强行重置代次。

| 动作 | 必查材料 |
| --- | --- |
| stop | 原人记录 reason、evidence、next_owner、boundaries、rollback、inflight_checked，以及 pending 中全部未知操作键，按字典序排列 |
| receive | 唯一接收者的 thread 和下一 generation，receiver_authorized、evidence、next_owner、checks。QA 与 REV 提供 independent 及 implementers。高风险或有未决操作时核实 external_checked |
| yield | 原人确认 stopped，先结清本人已派本地工作和写入。释放时注销旧代相关授权 |
| take | 指定接收人接任，先只读确认原人已释放 |
| confirm | 回读 revision、在任及边界，提供 readback、checks、evidence、next_owner。确认后另立新授权 |

checks 必须分别核实 identity、goal、scope、decisions、progress、evidence、next。yield、take、confirm 如有未知操作须提供当前 pending 和 external_checked。五步及 close 均必交 indexes_verified 及 index。index 内 authoritative 包含 task、version、evidence，pointers 每个必查项须与之相符。overview 和 memory 必查，项目自定义项追加到 settings.json 的 required_indexes 及权威状态页。check=pointers 仅比较输入。check=current_indexes 实读权威原文、状态页和受管指针。五步和 close 校验持久化结果。[受限操作](handoff-check.md)中的 repair_indexes、maintain_memory_index 和 reassign_receiver 有各自的执行者和独立批准，不互相授权。历史不得冒充当前结论。

## 任务及候选

1. grant 由在任主控指定唯一 grant、to 和五项范围 task、version、operation、environment、target。给他人授权时 recipient 附目标资格。revoke 按相同范围撤回。所有本地操作用 local，action 与 operation 完全相同，按次消耗。accept 引用有效 job 和工作项 target，QA 另附当前 test 再查构建，禁止重复接单。accept、recover 和 release 仅核本地单步，不得用于签收或外部放行。
2. write 的 target 使用规范项目相对路径。settings.json 的 write_roots 可按岗指定目录列表，缺省 FE、BE、QA、OPS 分别为 frontend、backend、tests、ops，PM 为 .commander/product，REV 只读。CTRL 仅可在 administrative 为真时维护 runs、handoffs、总览、控制状态、决策和名单。程序检查写域及重叠，不接管编辑器。开始受控写入后以回执 write 标识跟踪。业务写入使既有候选失效。
3. finish 引用 write 或 job，带 stopped 和 evidence。本人或已核实停写的主控 verified_stop 可登记。QA 正常完成由 sign 结清，异常取消须 cancelled，不能据此标绿。停用、超时和撤销授权均不证明已停写。
4. freeze 由主控提交已确认的 evidence 及 candidate。冻结 task、version、source、artifact、driver、controller、environment、implementers、cases、pm 和 tests，不附 receipts。tests 用每个 QA 用例名为键，值为下述指纹和完整构建清单 artifacts。指纹包括 task、case、scope、artifact、dependencies、environment、fixture、permission、driver、inputs、risk、purpose、source、version。部署环境在外部授权中单独绑定。不得改写同版基线，版本变化须重新冻结。
5. dispatch 的授权给 CTRL，target 为接收席位，unit 为稳定工作项。授权和执行均附 recipient 资格及 unit。QA 的 unit 是已冻结用例，执行须提供 build_evidence 和 test，含完整指纹、builds 列表中每项的 version、artifact、ready，以及 selfcheck、driver_end。通过后发出唯一 job。相同任务、版本、岗位及工作项跨批次去重。确需复现时先关闭前单，再说明 repeat_of、basis 和 new_objective。
6. sign 由独立岗位本人提交 receipt，target 为 case。附 actor、reviewer、time、evidence、role、method、result、independent、task、version、case、source、artifact、driver、environment。QA 附完整实跑资料及 job，method=run。REV 使用 REV 和 review，PM 使用 PM 和 accept。结果为 pass、fail、failed、conflict 或 blocked。一次失败不解决另一项失败。复验通过须以 resolves 指向全部未决的 receipt_id，支持单个标识或数组，另附新证据及 recheck_basis。保留旧结论。发现失败要立即登记，不能用文件复核、自测或主控代办替代独立签收。
7. close 由在任主控提供已确认的 accepted、当前版本及 index。程序检查适用候选、未结任务、交接、未知操作和缺失复核，再按模式撤销授权。用户验收、实际发布及业务验证分别汇报。

## 外部操作

commit、merge、push、deploy、migrate、update_record、external_verify 分别按[单项清单](../assets/release.md)立 grant。带 external_approval、reviewer、rollback、stop_condition。主控最小代办另填 exception、minimal_step、review_gap。代码类授权绑定 freeze 的 candidate_id。使用方核对审批人、有效期、环境、实际权限及停止条件。

- intent 由获准执行者提交，附在任 controller 资格、release_verified 和指定复核人的 reviewer_proof 资格。代码类提交 candidate，包含原冻结范围及当前全部有效 receipts。程序从登记重新核验完整结论。成功仅登记本次意图，external_executed 为 false。
- key 代表同一环境、版本、动作与目标。attempt_id 标识单次尝试。未知时只查状态。reconcile 附五项范围、key、attempt_id、verified_readback、唯一 evidence 和 result。仅本人、主控或另有 reconciliation_authorized 的在任者登记。确证 not_applied 后才可凭新批准和 retry_of 申请重试。done 后由指定独立复核人 review_operation 提交同一范围和尝试、verified_readback 及未使用过的独立 evidence。已执行的操作若须改派复核，主控仅可用 reassign_review，附新 approval、原范围、key、attempt_id、review_authorized、reason、reviewer 和 reviewer_proof。禁止重新发出外部动作。
- update_record 授权和意图都附完全一致的 record。before 与 current 是按稳定 id 核实的完整脱敏行，含 title、status。allowed 必须为枚举数组，附 desired、fixed、eligible。reconcile 的 after 必须等于预期整行，未执行时等于原行。重排后重新核实，不得修改其他字段。

## 记忆、反馈与诊断

memory 使用[工具说明](tools.md)字段。临近阈值或仍有额度但已达线时仅允许 handoff_only 为真的最小记忆，限 4096 字节且仍须核实恢复，锁定后用 stop 保全交接材料。发生写入异常先查 status 的 memory_pending。预览 repair_memory，核对原始授权、文件和 transaction 摘要，携带该摘要和最新 revision 再应用。restore 仅在原位置缺失且备份摘要匹配时恢复旧记忆，complete 补记已写事实，verified 确认已提交，aborted 终止未写事务，第三种内容保留现场。

control 的 feedback 按岗位、任务、版本、kind、unit 记录上次 fingerprint，重复时按配置提示一次。只读 evidence 的 check 可取 route、tests、acceptance、table、pointers。tests 提供 requests 和 index，只有指纹一致、就绪且独立实跑的结果可复用。跨版需 unaffected 的 from、to、case、basis、verified，终版 final 不跨版。mandatory、conflict 要重测，同批相同任务只排一次，独立复现 independent 单列。独立判断不授予执行权。

可运行的合成请求见开发包 tests/test_control.py、tests/test_gates_rc2.py、tests/test_evidence.py。只用于临时项目，严禁套用测试授权。
