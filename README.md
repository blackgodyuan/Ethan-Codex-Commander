# Ethan Codex Commander

用一句 **「启用主控模式」**，让 Codex 先拆解需求，再按确认的清单协调产品、前端、后端、测试、审核和运维。简单任务可以不建分支，复杂任务按需启用角色。你能在本地查看分工、交接、验收证据和待办。

**v0.1.0 预览版** · 项目级 Skill · Python 3.9+ 标准库 · 已在 macOS 验证

[交给 Codex 安装](#交给-codex-安装) · [交给 Codex 卸载](#交给-codex-卸载) · [独立试用](#独立试用) · [接入自己的项目](#接入自己的项目) · [隐私与权限](#隐私与权限) · [升级与卸载](#升级与卸载)

## 交给 Codex 安装

第一次使用建议先在一个空白项目中试用。用 Codex 打开**要接入的项目根目录**，把下面这段话发给它。

> 请从 https://github.com/blackgodyuan/Ethan-Codex-Commander 获取项目级 Skill。把源码放在当前项目之外的独立目录，先阅读 README.md 和 commander.py，检查 Python 版本、目标路径与现有规则。只预览本项目安装，告诉我将修改哪些文件。等我确认后再执行安装并运行 doctor。保留已有 AGENTS.md，不修改全局配置，不提交、不推送、不创建角色会话。若发现现有主控规则或冲突，请停止并说明。

安装成功后，在**目标项目**新建会话，发送以下内容。

> 启用主控模式。请核实当前项目、在任主控和实际可用的会话工具。我的需求是为 README 增加一个首次使用示例。请把初始化和任务拆分放进同一份清单，等我确认后再执行。只做本地验收。

首次启动应先看到涉及的路径、任务负责人、可用能力、验收条件和待确认事项。确认后才创建本项目的运行记录。工具权限不足时，主控应说明需要人工完成哪些步骤。

## 交给 Codex 卸载

先等当前任务停止写入。用 Codex 打开**要卸载的项目根目录**，新建会话，复制下面这段话即可。

> 请只卸载当前项目的 Codex Commander。优先使用安装时的源码目录。如果源码已丢失，请从 https://github.com/blackgodyuan/Ethan-Codex-Commander 获取匹配版本，放在项目外。先核对项目路径和安装清单，在源码目录运行 `python3 -B commander.py uninstall --project "目标项目根目录的绝对路径"` 预览，列出将移除和保留的内容，等我确认后再加 `--apply` 执行。
>
> 请保留 `AGENTS.md` 中的其他规则和 `.commander/` 下的全部记录。不修改全局配置或其他项目，不删除或归档会话，不提交或推送。如果发现手动修改或安装信息不一致，停止并说明，避免强制删除。完成后请核实启动段和项目级 Skill 已移除，并汇报保留项。

卸载后，新建会话即可按项目原有规则继续工作。如果安装器曾新建 `AGENTS.md`，且文件里只有它添加的启动段，卸载时会一并移除该文件。也可以[在终端手动卸载](#升级与卸载)。

## 独立试用

适合想先看效果、暂时不动现有代码的人。以下命令使用 macOS 或 Linux 风格的终端。请在现有业务仓库之外的可写目录运行。Windows 环境尚未验证。

### 1. 获取源码

```sh
git clone https://github.com/blackgodyuan/Ethan-Codex-Commander.git
cd Ethan-Codex-Commander
python3 --version
```

也可[下载主分支 ZIP](https://github.com/blackgodyuan/Ethan-Codex-Commander/archive/refs/heads/main.zip)，解压后进入包含 `commander.py` 的目录。下载 ZIP 无需安装 Git。以下步骤请在同一个终端窗口执行。

### 2. 创建练习项目并预览

仓库里的 [commander-playground](commander-playground/README.md) 提供一份练习文档。下面的命令会将它复制到源码旁边的新目录。请记下打印出来的项目路径。

```sh
PROJECT="$(mktemp -d ../commander-demo.XXXXXXXX)" &&
  cp commander-playground/README.md "$PROJECT/README.md" &&
  (cd "$PROJECT" && pwd) &&
  python3 -B commander.py install --project "$PROJECT"
```

核对预览中的路径。安装器会向目标项目的 `AGENTS.md` 追加启动段，并写入 `.agents/skills/codex-commander/`。如果创建目录或预览失败，请先查明原因。

### 3. 安装并检查

```sh
python3 -B commander.py install --project "$PROJECT" --apply
python3 -B "$PROJECT/.agents/skills/codex-commander/scripts/workspace.py" doctor --project "$PROJECT"
```

输出中的 `installation` 为 `verified` 表示文件校验通过。首次看到 `state` 为 `uninitialized` 属于正常结果。用 Codex 打开第 2 步打印的练习目录，新建会话并发送「启用主控模式」。可直接使用练习文档里的任务。

| 检查结果 | 含义 |
| --- | --- |
| `uninitialized` | 已安装，等待确认初始化 |
| `ready` | 本地记录已初始化，仍需核实调度权 |
| `unverified` | 本地脚本无法验证相应客户端能力，需在会话中核对 |

## 接入自己的项目

在框架源码目录运行。把示例路径换成**已经存在的目标项目**，可使用绝对路径。Git 项目选择仓库根目录。源码与目标目录应相互独立，避免嵌套。

```sh
PROJECT="../my-project"
python3 -B commander.py install --project "$PROJECT"
```

确认目录、文件和现有规则后，执行[安装并检查](#3-安装并检查)中的两条命令。对相同版本重复安装会提示「无需变更」。已安装项目各自保存配置和会话身份。团队若把入口和 Skill 一起提交到业务仓库，其他成员获取后请先运行 doctor，分别初始化本地记录。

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

已确认同一需求的补充、返工和复测优先交给原角色。跨需求依据业务相关性、状态、独立性与上下文余量判断。角色首次达到默认 80% 后停止接新任务，在安全节点交接。主控默认完成三次压缩后再次达到 80% 才锁定交接，超出压缩次数另有兜底。

旧代经接续核实后进入归档检查。临时增援仍有必要依赖时暂缓。归档须逐个核实项目与会话 ID、后代任务和原始授权，并回查已归档和未归档两份列表。检查由主控在规定节点执行，无常驻后台进程。

参阅 [Skill 入口](skills/codex-commander/SKILL.md)、[分工与复用](skills/codex-commander/references/workflow.md)、[上下文与接续](skills/codex-commander/references/continuity.md)、[归档核验](skills/codex-commander/references/archiving.md)。

## 隐私与权限

| 目标项目中的位置 | 内容与分享建议 |
| --- | --- |
| `AGENTS.md`、`.agents/skills/codex-commander/` | 启动入口、Skill 文件及安装校验清单。团队接入前先查看差异 |
| `.commander/identity.json` | 项目绝对路径和实例标识，仅保留在本机 |
| `.commander/settings.json` | 角色名称、交接占比和压缩次数。可参考[默认配置](skills/codex-commander/assets/settings.json) |
| `.commander/controller-state.md`、`roster.md` | 调度权、会话标识和历史链接，按内部资料处理 |
| `.commander/` 下的 `runs/`、`handoffs/`、`product/`、总览和决策 | 任务、业务规则、交接和验收记录。需要分享时另行提取脱敏结论 |

- 安装器只写指定项目。初始化会在 `.commander/` 内生成局部 Git 忽略规则。请勿强制添加、同步或打包该目录。忽略规则不能保护已被跟踪的文件。
- 分享工具时发仓库链接或使用下方的源码打包命令。不要发送已使用过的项目副本、会话日志、密钥或终端输出原文。doctor 会输出绝对路径，截图前请遮盖。
- 本地校验脚本不会主动联系其他会话。独立会话、跨会话消息、接管、日志读取和归档取决于当前客户端与授权。仅在有权限时读取本项目指定会话的必要记录。读数无法核实时标为未知。
- 在 [settings.json](skills/codex-commander/assets/settings.json) 对应的本地副本中，`roles` 可改显示名称，`handoff_percent` 可取 71 至 100 的整数，`controller_compactions` 可取 0 至 10 的整数。修改设置不会清除已经锁定的交接状态。

## 升级与卸载

先结束在途写入。在新版本的源码目录重新设置 `PROJECT`，指向原目标项目。先看不带 `--apply` 的预览，确认后再执行下一条。

**升级**仅更新受管理的 Skill 文件，保留项目运行记录。

```sh
python3 -B commander.py install --upgrade --project "$PROJECT"
python3 -B commander.py install --upgrade --project "$PROJECT" --apply
```

**卸载**移除托管启动段和 Skill，保留原有项目规则及 `.commander/`。卸载不会删除或归档任何会话。

```sh
python3 -B commander.py uninstall --project "$PROJECT"
python3 -B commander.py uninstall --project "$PROJECT" --apply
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

测试使用临时项目和合成日志，覆盖安装、升级、卸载、项目隔离、阈值计算与归档判断。真实客户端的派单、自然压缩、并发重入和归档仍需在独立项目中验证。打包器按固定文件清单生成 `dist/codex-commander-0.1.0.zip` 并输出 SHA-256。
