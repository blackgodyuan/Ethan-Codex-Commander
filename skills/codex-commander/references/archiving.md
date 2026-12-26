# 角色归档与回查

仅在任主控持有本轮明确授权时执行。启动及接管完成、每次压缩恢复、角色接续后、本地交付前、用户验收通过后复查。范围是本项目旧代、临时增援和历史遗漏。没有候选也记录时间和结果。流程设计、无关对象、主控、当前常驻和已归档对象不纳入本流程。

1. A 增强版适用于常驻和候补的旧代。旧代已停写、已安全交出，接收方真实可读并明确承接，主控更新并回读登记后，立即核验归档，无需等待整轮验收。
2. C 智能判断适用于交付完的临时增援。知识已留存、无后续依赖时立即核验归档。确需原会话复测、复审、发布验证或处理未决项时暂缓。登记原因、责任人、解除条件和下次复查点。候补身份和可能复用本身不足以保留。
3. 每次重查状态页、原始授权、项目、真实 ID、最新轮次、停写、重入、未处理输入、所有后代和依赖。检查归档是否可能连带其他对象。存在不确定或无法核实时暂缓。保留结论、历史链接与知识。只能按核实的单个 ID 操作，禁止按标题、批量推断和删除。
4. 归档前后分页获取同一项目的完整未归档与已归档列表。目标须唯一地从前者进入后者，其他对象不变。异常立即暂停受影响操作，先核实实际结果。确认失败、原目标仍未归档且安全条件仍成立才可单项重试。归档失败不撤销已验证的接续。
5. 登记在任、待交接、交接中、已交接待归档、已归档、暂缓或失败。交付报告数量、时间、实际 ID、例外和后续责任，区分接续成功和归档成功。

## 可选只读校验

`python3 -B .agents/skills/codex-commander/scripts/checks.py candidate --project .` 从标准输入读取单一 JSON 对象。root 与 instance 来自当前项目 identity.json。id 是候选真实 ID，protected 是经核实的受保护 ID 数组。对未核实的字段请省略。以下字段均须有独立证据才可填 true。

| 字段 | 须核实的事实 |
| --- | --- |
| authorized、controller_verified | 原始授权覆盖此对象，当前主控在任 |
| identity_verified、fresh_readback | 身份与项目相符，最新回查仍符合条件 |
| stopped、work_closed_or_transferred | 已停写且任务结束或安全移交 |
| descendants_clear、no_pending_input | 无连带风险，无排队或重入 |
| dependencies_clear、knowledge_saved、links_preserved | 无未交依赖，证据与链接已保留 |

旧代 kind 填 old，另需 successor 为接收 ID、handoff_verified 为 true。增援 kind 填 temporary，另需 delivered 为 true、needs_original 为 false。eligible 只是依据所给信息的建议，不能授予权限。hold 表示暂缓。

同一命令将 candidate 换为 receipt 可核对双表。输入 root、instance、id、before、after，后两项各含 active 和 archived 两个完整 ID 数组。confirmed 仅说明提供的集合差值符合预期。校验器不连接客户端，不替代真实工具回执。

增援还须核对 roster.md。临时角色输入 domain_locked 和 ongoing_domain_need 均须明确为 false 才能建议归档。前者指当前承担的用户锁定职责，后者要求独特专长且已有明确持续需求。为 true 或无法核实时暂缓，记录依据、责任和下一复查点。长期不用按原节点复核，无自动到期。必要知识留存后，同岗已有可用人选且无依赖的临时角色照常收尾。旧代成功接续并转移锁定关系后按 old 另行核验。
