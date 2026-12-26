# Ethan Codex Commander

**v0.4.0** · 项目级 Codex Skill · Python 3.9+ 标准库 · 已在 macOS 验证

在 Codex 中打开**你要使用的项目根目录**，发送一句话。安装时由 Codex 获取框架、检查项目、写入启动入口、初始化空白记录并验证。卸载时使用项目自带的卸载程序，原下载目录已删除也能用。

## 交给 Codex 安装

```text
帮我把 https://github.com/blackgodyuan/Ethan-Codex-Commander 按 README 安装到当前项目并初始化。
```

看到 `installation: verified`、`state: ready`、`offline_uninstall: true` 后，在**同一项目新建会话**，发送以下内容。

```text
启用主控模式
```

主控先核实项目和会话能力。你也可以把启动语和需求一起发出，例如「启用主控模式，先给我一份补充 README 示例的拆分清单，等我确认后再执行」。安装不会预建角色会话或继承业务授权。

如需指定本版，可直接说“请按仓库 README 把当前项目的 Codex Commander 更新到 v0.4.0，保留已有偏好和运行记录”。默认稳定版与明确指定的标签要分开核对。

## 第一次启用与领域分析

第一次成功启用时会看到一次简短提示。可以不选模式，直接发需求。普通安装、查看和预览不会提前消耗引导。只有成功展示并获准记录后才能跨会话记住。更换主控或重装沿用同一项目的记录。

| 本次范围 | 直接发送 | 主控如何处理 |
| --- | --- | --- |
| A 渐进式 · 默认 | 启用主控模式 | 快速识别业务与公共技术结构，空白项目也能用，随任务深入。 |
| B 完整式 | 启用主控模式，完整分析当前项目 | 先列范围、预计工作量、角色和维护清单。确认后分批核查，汇报覆盖、差异和缺口，不擅自修复。 |
| C 指定式 | 重点分析订单和权限 | 深入指定领域，仅按需查依赖。在授权任务内也可直接用此范围。 |

三种范围共享项目知识，一次选择不锁定后续需求。分析中断后，先核对进度、原授权和版本，再继续。初始化只补缺，重新分析只校正变化。重置需要明确要求和可恢复的备份。

| 可以对主控说 | 行为 |
| --- | --- |
| 查看项目领域、查看当前战队、查看角色专长 | 只读查询领域或本地角色档案 |
| 重新分析项目领域、完善领域知识库、合并订单和售后领域 | 核实边界和有效来源，涉及锁定先确认 |
| 订单后端优先交给墨子、锁定该安排、解除锁定 | 优先可调整，锁定随英雄换代，替换责任人需确认。也可以排除某项职责 |
| 查看主控偏好、关闭个人偏好、开启个人偏好、恢复内置偏好 | 默认采用随包预设，关闭后保留自定义值。恢复默认不删除旧值，重新开启可继续使用 |
| 分析最近 10 轮的角色利用率 | 从真实派单记录按需统计，接续、无法分类和不可比情况单列 |

**岗位先于领域。** 角色按岗位分别记录了解、熟悉或专长及证据。测试专家可提供权限回归场景，业务逻辑仍由后端在获准范围内修改。无需为每个领域常驻六个角色。详见[领域与偏好](skills/codex-commander/references/domains.md)和[更新记录](CHANGELOG.md)。

## 交给 Codex 卸载

先结束项目内的在途写入，在已安装项目的会话里发送以下内容。

```text
卸载主控模式
```

v0.2.0 起支持离线卸载。它只移除项目级 Skill 和 `AGENTS.md` 中由本工具添加的规则段。原有规则、后来追加的文字、`.commander/` 记录和聊天都保留。如果 `AGENTS.md` 是安装器新建的且已无其他内容，卸载时会移除该文件。卸载后在新会话里继续普通开发。

| 在当前项目发送 | 行为 |
| --- | --- |
| 检查主控模式 | 只读检查版本、文件完整性和本地记录状态 |
| 更新主控模式 | 获取新版本，核对后更新受管理文件，保留本地配置与历史 |
| 只预览卸载主控模式，不执行 | 列出拟移除的内容，不写入项目 |

**已有 v0.1.0、v0.2.0 或 v0.3.0 的用户**可以发送「请按 https://github.com/blackgodyuan/Ethan-Codex-Commander 的 README 将当前项目的主控模式升级到最新版」。升级会替换旧的托管启动段，同时安装离线卸载程序。若只想移除旧版，按[旧版卸载](#旧版卸载)操作。

一句话操作依靠 Codex 读取安装说明或项目入口。首次安装和在线更新需要访问仓库。客户端可能要求批准网络或文件操作。目标不明确、已有规则冲突或文件被手动改动时会停下说明。不会修改全局配置。

[独立试用](#独立试用) · [给 Codex 的执行说明](#给-codex-的执行说明) · [接入自己的项目](#接入自己的项目) · [隐私与权限](#隐私与权限) · [升级与卸载](#升级与卸载)

## 给 Codex 的执行说明

仅当用户本人明确要求安装、更新或卸载时执行对应操作。阅读、提问、引用示例或否定句不授权写入。无需用户填写本机路径。只处理用户指定的当前项目，不要提交、推送、建会话或接管业务。

1. 确认当前会话所属的实际目标项目根目录。Git 项目使用仓库根。先检查 Python 版本、项目规范、原有改动和是否有冲突或其他写入。多项目或目标不明确时先核实。不要以下载目录代替用户的项目。
2. **全新安装或更新**时，从本仓库取得源码并放在项目外的独立临时目录。优先核对[最新正式发布](https://github.com/blackgodyuan/Ethan-Codex-Commander/releases/latest)与版本标签，排除草稿、预发布和 dev。客户指定版本时核对指定标签。下面示例固定使用本版稳定标签，若最新正式版更新则使用对应标签及其说明。若尚无正式 Release，可用与稳定 main 的 README 明确对应且已核实的版本标签。无法核实来源、版本或完整性则停止，不自动改用开发分支。检查来源和脚本，进入目标项目根目录，将 `SRC` 设为包含 `commander.py` 的实际源码目录的绝对路径。以下为首次安装的完整示例，在目标项目中运行，保持同一个终端上下文。

```sh
SRC="$(mktemp -d)" &&
  git clone --depth 1 --branch v0.4.0 https://github.com/blackgodyuan/Ethan-Codex-Commander.git "$SRC" &&
  python3 -I -B "$SRC/commander.py" install --init --apply
```

3. 已经取得并核实稳定版本源码时直接执行最后一条命令。明确请求**更新**时改用 `python3 -I -B "$SRC/commander.py" install --upgrade --init --apply`。先按下文升级说明核对备份与预览。普通安装发现版本差异时不要强制升级。
4. 明确请求**卸载**时跳过获取源码和安装，在目标根目录执行 `python3 -I -B .agents/skills/codex-commander/scripts/manage.py uninstall --apply`。明确请求**检查**时执行 `python3 -I -B .agents/skills/codex-commander/scripts/workspace.py doctor --project .`。只有 v0.1.0 需要外部卸载器。
5. 明确操作且范围清楚时直接完成检查、执行与结果核验。用户只要求预览时去掉 `--apply`。核对命令退出状态和回读结果，报告实际变更与保留项。出错先停止并说明原因，禁止绕过校验手动删除。

## 独立试用

首次试用可以创建一个独立的练习项目。以下命令使用 macOS 或 Linux 风格的终端，Windows 尚未验证。从现有业务仓库之外的可写目录开始，在同一个终端中运行。

### 1. 获取源码

```sh
git clone --branch v0.4.0 https://github.com/blackgodyuan/Ethan-Codex-Commander.git
cd Ethan-Codex-Commander
python3 --version
```

也可[下载本版标签源码](https://github.com/blackgodyuan/Ethan-Codex-Commander/archive/refs/tags/v0.4.0.zip)，解压后进入含 `commander.py` 的目录。

### 2. 创建练习项目并预览

下面的命令会把[练习文档](commander-playground/README.md)复制到源码旁边的新目录。记下打印的项目路径。

```sh
PROJECT="$(mktemp -d ../commander-demo.XXXXXXXX)" &&
  cp commander-playground/README.md "$PROJECT/README.md" &&
  (cd "$PROJECT" && pwd) &&
  python3 -I -B commander.py install --project "$PROJECT" --init
```

### 3. 安装并检查

```sh
python3 -I -B commander.py install --project "$PROJECT" --init --apply
```

打开第 2 步打印的练习目录，新建 Codex 会话，发送「启用主控模式」。可直接使用练习文档里的任务。

| 结果 | 含义 |
| --- | --- |
| `verified` | 安装清单、项目入口和 Skill 文件已核实 |
| `ready` | 本地记录已初始化，仍需核实调度权 |
| `unchecked` / `uninitialized` | 手动安装省略了 `--init` 时，安装器未执行初始化，doctor 可报告尚未初始化。用上面的命令补齐 |
| `unverified` | 脚本无法验证桌面端会话工具，需在会话中核实 |

## 接入自己的项目

在框架目录将 `PROJECT` 设为目标项目根目录。源码和目标必须是相互独立的目录。安装、升级和卸载默认只预览，加 `--apply` 才写入。

```sh
PROJECT="../my-project"
python3 -I -B commander.py install --project "$PROJECT" --init --apply
```

同版本重复执行会保留历史和配置。团队成员如果已经从业务仓库获得受管理的 Skill 和启动段，可在目标根目录直接运行 `python3 -I -B .agents/skills/codex-commander/scripts/workspace.py init --project . --apply` 初始化各自的空白记录。

## 主控怎样工作

1. **明确需求。** 主控先读项目规范和现有记录，合并待澄清问题。原型、跨模块流程和高风险规则可由产品角色先做获准的只读分析。
2. **确认一次。** 清单列出任务、可写文件、角色与会话复用、依赖、审核深度、交付终点和授权。超范围、变更验收标准或新增权限时再确认。
3. **协调执行。** 一个目录一次执行一轮写入，每个文件同时只有一个负责人。范围内的返工、复测和改派由主控跟进。代码审核独立于实现。
4. **核验交付。** 主控汇总同一版本的测试、审核和适用的产品验收结果，区分本地结果、用户验收和线上发布。默认只交付本地验收。

| 岗位 | 典型交付 |
| --- | --- |
| CTRL 主控 | 拆分清单、调度、证据汇总和未决事项 |
| PM 产品 | 原型分析、业务规则、模块规格和验收场景 |
| FE 前端 / BE 后端 | 页面与交互、接口与数据实现 |
| QA 测试 / REV 审核 | 可复现的测试结果、独立审核与复查 |
| OPS 运维 | 获得明确授权后的环境核对、发布证据与回退方案 |

已确认同一需求的补充、返工和复测优先交给原角色。跨需求依据业务相关性、状态、独立性与上下文余量判断。首次进入 70% 至交接线之间时，角色保存工作记忆，结合剩余空间、预期增量和交接预留判断能否接相关短单。

| 身份 | 默认完成压缩次数上限 | 达到默认 80% 并锁定交接的窗口 |
| --- | ---: | --- |
| 主控 | 3 | 第 4 窗 |
| 常驻产品、前端、后端 | 2 | 第 3 窗 |
| 常驻测试、审核、运维 | 1 | 第 2 窗 |
| 临时增援 | 0，当前任务必要时可在锁定前获一次例外 | 首窗或例外的第 2 窗 |

仍有额度时，分支达线先保存快照并暂停接新单。每次实际压缩后核实身份、需求、边界、决策、进度、证据和剩余责任。无法可靠压缩或恢复时回到安全交接。最终达线或超额压缩时锁定。常驻工作已完成可停接单，下一次确有工作再建接收方。无后续依赖的已结束增援在核验后直接收尾。

旧代经接续核实后进入归档检查。临时增援仍有必要依赖时暂缓。归档须逐个核实项目与会话 ID、后代任务和原始授权，并回查已归档和未归档两份列表。检查由主控在规定节点执行，无常驻后台进程。

参阅 [Skill 入口](skills/codex-commander/SKILL.md)、[分工与复用](skills/codex-commander/references/workflow.md)、[上下文与接续](skills/codex-commander/references/continuity.md)、[归档核验](skills/codex-commander/references/archiving.md)。

## 怎样看出工作跑偏

主控把原目标、偏差、证据和下一步放在前面。可以直接追问“哪里偏离了原要求”“展开 A2 依据”“为什么要新建角色”或“本轮 Token 花在哪”。没有新进展不重复发清单。

| 状态 | 用户是否需要行动 |
| --- | --- |
| 需你决定 | 需要。主控说明原要求、选项及影响，仅暂停受影响工作 |
| 暂停核验 | 暂不需要。例如审核构建 18、测试构建 17，先补验同版 |
| 已纠偏 | 不需要。主控列出偏差、修正及通过的复验证据 |
| 按计划 | 不需要。只报变化和未完成事项 |
| 本地验收通过 | 等待用户验收。提交、推送和部署结果单列 |

[汇报示例和预算](skills/codex-commander/references/workflow.md#向用户汇报) · [用量和记忆工具](skills/codex-commander/references/tools.md)

窗口与用量按真实证据分别核实。缺少可靠窗口标识时允许单独统计有依据的记录，不能自动判定适合继续派单。普通 JSONL 使用标准库，读取压缩日志需已有的 zstd 命令。没有解码器时显示原因，不自动安装。脚本不代替客户端派单、压缩、审核或归档。

## 隐私与权限

| 目标项目中的位置 | 内容与分享建议 |
| --- | --- |
| `AGENTS.md`、`.agents/skills/codex-commander/` | 启动入口、Skill 文件及安装校验清单。团队接入前先查看差异 |
| `.commander/identity.json` | 项目绝对路径和实例标识，仅保留在本机 |
| `.commander/domains/` | 本地知识索引与摘要。仅在明确开启团队共享后使用脱敏的项目文档目录，如 `docs/domains/`。同一摘要只维护一份。 |
| `.commander/recovery/` | 旧版安装恢复点，含项目私有数据，禁止提交或分发。 |
| `.commander/settings.json` | 角色名称、交接占比和压缩次数。可参考[默认配置](skills/codex-commander/assets/settings.json) |
| `.commander/controller-state.md`、`roster.md` | 调度权、会话标识和历史链接，按内部资料处理 |
| `.commander/` 下的 `runs/`、`handoffs/`、`product/`、总览和决策 | 任务、业务规则、交接和验收记录。需要分享时另行提取脱敏结论 |

- 安装器只写指定项目。初始化会在 `.commander/` 内生成局部 Git 忽略规则。请勿强制添加、同步或打包该目录。忽略规则不能保护已被跟踪的文件。
- 分享工具时发仓库链接或使用下方的源码打包命令。不要发送已使用过的项目副本、会话日志、密钥或终端输出原文。doctor 会输出绝对路径，截图前请遮盖。
- 本地校验脚本不会主动联系其他会话。独立会话、跨会话消息、接管、日志读取和归档取决于当前客户端与授权。仅在有权限时读取本项目指定会话的必要记录。读数无法核实时标为未知。
- 在 [settings.json](skills/codex-commander/assets/settings.json) 对应的本地副本中，`roles` 可改显示名称，`handoff_percent` 可取 71 至 100 的整数，`controller_compactions` 可取 0 至 10 的整数。修改设置不会清除已经锁定的交接状态。

### 本地查看和验证

内置[个人预设](skills/codex-commander/assets/preferences.json)随版本分发。未设置时自动开启。项目偏好单独存在本地，显式关闭优先，重装不重置。新电脑只自动得到同版本内置预设。不要搬运运行目录。可在安装后的项目根运行以下只读示例。

```sh
D=.agents/skills/codex-commander/scripts/domains.py
python3 -I -B "$D" show
python3 -I -B "$D" plan --mode C --target 订单
python3 -I -B "$D" stats --last 10
```

脚本给出本地状态和计划，实际语义分析由 Codex 完成。偏好与引导的写命令详见[操作说明](skills/codex-commander/references/domains.md)。运行中显式配置优先于内置默认，展示风格不提供任何权限。

## 升级与卸载

### 升级

从 v0.1.0、v0.2.0 或 v0.3.0 升级时先结束在途写入，保全旧源码版本和当前项目私有记录。核对项目归属和安装差异，预览无误后执行。跨版本升级已初始化项目时，安装器在本地 recovery 下核验并保留旧入口、原 Skill、身份和配置副本。旧项目缺少 role_compactions 时读取本版岗位默认值，已有交接线、主控额度、偏好、锁定、历史身份和运行记录保留。新额度不能解除原有锁定。旧项目索引在首次获准维护时补齐，不重建身份，不批量回填或归档。

```sh
PROJECT="../my-project"
python3 -I -B commander.py install --upgrade --init --project "$PROJECT" &&
  python3 -I -B commander.py install --upgrade --init --project "$PROJECT" --apply
```

### 回退

安装过程中校验失败时保留原有记录并回滚托管替换。成功升级后若要降级，先取得明确授权，停止写入，保留最新记录和当前源码。在独立环境以合成项目验证目标旧版本，再用当前版本离线卸载托管入口，核对其余规则和数据仍在，从可信旧标签重新安装旧版并运行其 doctor。不要用旧安装器直接覆盖新入口。原始恢复点供差异核对，勿整份覆盖后来修改的规则或复制其他项目身份。未能恢复时保留两版证据停止操作。

### 离线卸载

在**已安装项目根目录**运行。第一行只预览，第二行执行并回读，无需仓库或网络。

```sh
python3 -I -B .agents/skills/codex-commander/scripts/manage.py uninstall
python3 -I -B .agents/skills/codex-commander/scripts/manage.py uninstall --apply
```

### 旧版卸载

v0.1.0 没有内置卸载程序。可发送「请用 https://github.com/blackgodyuan/Ethan-Codex-Commander 的最新版安装器卸载当前项目的旧版主控模式，保留记录」。也可在框架源码目录运行以下命令。

```sh
PROJECT="../my-project"
python3 -I -B commander.py uninstall --project "$PROJECT" --apply
```

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 说了启动语没有响应 | 在目标项目新建会话，明确输入 `$codex-commander 启用主控模式`，检查项目是否受信任、指令是否加载 |
| 提示已有主控规则、同名 Skill 或覆盖文件 | 保留原有文件，先核对旧入口、`AGENTS.override.md` 与维护方式。避免叠加两套主控 |
| 提示指令过长 | 安装器会在合并后超过 32 KiB 时停止。提取详细规范到独立文件，在入口中保留必要指引 |
| 提示入口或 Skill 已变动 | 先备份并比较本地修改。安装器会拒绝直接覆盖手改的托管文件 |
| 项目移动后绑定不匹配 | 暂停派单。核实项目身份，备份旧记录后再单独初始化，仅迁入已核实的必要资料 |
| 客户端缺少会话工具 | 使用拆分清单与人工交接，相关自动操作保留为待办 |

## 本地验证与打包

在框架源码目录运行。

```sh
python3 -B -m unittest discover -s tests -v
python3 -B package.py
```

测试使用临时项目和合成日志，覆盖安装、升级、卸载、项目隔离、阈值计算与归档判断。真实客户端的派单、自然压缩、并发重入和归档仍需在独立项目中验证。打包器按固定文件清单生成 `dist/codex-commander-0.4.0.zip` 并输出 SHA-256 和同名 `.zip.sha256` 文件。用 `shasum -a 256 -c codex-commander-0.4.0.zip.sha256` 在包所在目录验证自建发行包。GitHub 自动生成的标签源码包不适用此摘要。
