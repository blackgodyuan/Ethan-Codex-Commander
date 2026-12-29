"""Classify project-owned Commander references without editing or echoing project text."""
from html import unescape
import re
import unicodedata

from manage import BEGIN, END, ROUTE

# Keep the managed command vocabulary and the project-side check in sync.
COMMANDS = tuple(re.findall(r"「([^」]+)」", ROUTE)) + ("$codex-commander",)
TERMS = {term.replace(" ", "").lower(): term for term in
         COMMANDS + ("主控协作模式", "总控会话", "多会话协作")}
LINK = re.compile(r"\[([^\[\]]+)\]\([^()]*\)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
# Full-line positive forms only. Quotes, a leading '示例' or a negation somewhere
# in a rule are insufficient to waive the rest of a compound instruction.
REFERENCE = re.compile(
    r"(?:(?:本行|本文|这里|此处|以下|这)?(?:是|为|仅为|只是|仅作|仅供|仅)?"
    r"(?:文档|命令示例|命令说明|启动语|使用说明|说明|示例|引用|提及|注释|帮助|参考|参见|详见|例如|比如|关键词|关键字|术语|演示|输入示例|发送示例){1,3}"
    r"(?:中出现|中提及|中引用|中|为|是|见)?[,:]?|(?:只|仅)(?:引用|提及))?"
    r"@(?:[、,或和]@)*"
    r"(?:(?:的|是|仅为|仅作|只是|仅是|作为|为)?(?:一个)?(?:说明|示例|引用|命令|启动语|使用说明|文档|用法|帮助|介绍|字样|关键词|触发词|相关说明))?"
    r"(?:[,。]?(?:时)?(?:请勿|不会|不要|不应|不|禁止|并非|并不|不代表|不等于)"
    r"(?:触发|执行|启动|启用|生效|激活|授权|启动指令|启动命令)(?:主控模式|主控|任何操作)?)?[。.!]?"
)
EXTENSION = re.compile(
    r"(?:(?:项目扩展|项目约束|补充规则):)?(?:在)?(?:启用主控模式后|主控协作模式[下时]|多会话协作[时中]|总控会话中)[,]?"
    r"(?:也|仍然|仍|还|同时)?(?:应当|需要|必须|需|须|应)?(?:遵循|遵守|沿用|执行|遵照)"
    r"(?:当前|本)?项目(?:的)?(?:已有|现有|原有|专属|自定义)?"
    r"(?:(?:代码|编码|开发|测试|审核|交付|验收|安全|前端|后端|文档|命名|提交|协作|构建|设计|业务)[、和及与]?){0,6}"
    r"(?:规范|规则|约束|标准|要求)[。.!]?"
)
DIRECTIVE = re.compile(r"使用|发送|启用|触发|启动|接管|派单|调度|授权|指派|读取|载入|加载|执行|切换|卸载|调用|运行|改用|入口|转交|时|收到|输入|发出")
ADVICE = {
    "说明引用": "保留原文",
    "项目扩展": "保留项目约束",
    "历史流程": "核对本节的旧调度规则，分离项目约束",
    "重复入口": "核对触发条件和调用目标，避免两个入口同时生效",
    "待核实": "保留现场，确认上下文和归属",
}


def visible_text(line):
    text = unicodedata.normalize("NFKC", unescape(line)).lower()
    text = re.sub(r"[\s\u200b\ufeff*_`「」『』“”‘’\"']", "", text)
    # Inspect the visible label, including a trigger split across a link.
    text = LINK.sub(r"\1", text)
    return re.sub(r"^(?:>|#|[-+]|\d+[.)])+", "", text)


def classify(line, text):
    """Return a classification and only the matched vocabulary, never local prose."""
    tokens = [term for key, term in TERMS.items() if key in text]
    if not tokens:
        return None
    if EXTENSION.fullmatch(text):
        return "项目扩展", tokens
    if re.fullmatch(r"(?:原有|旧版|旧|历史)?(?:主控协作模式|多会话协作|总控会话)(?:流程|规则)?", text):
        return "历史流程", tokens
    # Use a placeholder for each exact mention. A literal @ is never a placeholder.
    basic = text.replace("@", "?")
    for term in TERMS:
        basic = basic.replace(term, "@")
    if not re.fullmatch(r"[@、,或和。.!]+", basic) and REFERENCE.fullmatch(basic):
        return "说明引用", tokens
    if basic.rstrip("。.!") == "@" and (line.lstrip().startswith(">") or
                                        re.fullmatch(r"\s*\[[^\]]+\]\([\w./-]+\.md(?:#[\w-]+)?\)\s*", line)):
        return "说明引用", tokens
    if DIRECTIVE.search(basic) or basic.rstrip("。.!") == "@":
        return "重复入口", tokens
    return "待核实", tokens


def visible_line(line, number, comment):
    """Drop comments only, not adjacent rules or literal inline delimiters."""
    visible = []
    offset = 0
    ticks = None
    literal = False
    # Backtick runs match only runs of the same length. Keep code content
    # visible for command detection, but never start an HTML comment inside it.
    for marker in re.finditer(r"`+|<!--|-->", line):
        token = marker.group()
        if comment:
            if token == "-->":
                comment = None
                offset = marker.end()
            continue
        prefix = line[offset:marker.start()]
        escaped = (len(prefix) - len(prefix.rstrip("\\"))) % 2
        if token.startswith("`"):
            if ticks == token:
                ticks = None
            elif ticks is None and not escaped:
                ticks = token
        elif token == "<!--":
            if ticks or escaped:
                literal = True
            else:
                comment = number
        visible.append(prefix)
        if not comment:
            visible.append(token)
        offset = marker.end()
    if not comment:
        visible.append(line[offset:])
    return "".join(visible), comment, bool(literal and ticks)


def check_entries(raw, managed):
    """Skip exactly the verified managed span. Keep physical source line numbers."""
    start = end = None
    if managed:
        pos = raw.index(BEGIN)
        start = len(re.split(r"\r\n?|\n", raw[:pos]))
        end = len(re.split(r"\r\n?|\n", raw[:raw.index(END)]))
    issues = []
    previous = ""
    fence = comment = None
    for number, line in enumerate(re.split(r"\r\n?|\n", raw), 1):
        prior, previous = previous, ""
        if start is not None and start <= number <= end:
            if number == start and (comment or fence or line != BEGIN):
                issues.append((number, "待核实", ["托管入口边界"]))
            continue
        if fence:
            mark, _ = fence
            if re.fullmatch(r" {0,3}" + mark[0] + "{" + str(len(mark)) + r",}[ \t]*", line):
                fence = None
            continue
        opening = FENCE.match(line)
        if not comment and opening and not (opening[1][0] == "`" and "`" in opening[2]):
            fence = opening[1], number
            continue

        visible, comment, ambiguous = visible_line(line, number, comment)
        if ambiguous:
            issues.append((number, "待核实", ["行内注释边界"]))
        text = visible_text(visible)
        if prior and text:
            split = [term for key, term in TERMS.items()
                     if any(prior.endswith(key[:i]) and text.startswith(key[i:]) for i in range(1, len(key)))]
            if split:
                issues.append((number - 1, "待核实", split + ["跨行"]))
        previous = text
        finding = classify(visible, text)
        if finding:
            issues.append((number, *finding))
    if fence:
        issues.append((fence[1], "待核实", ["未闭合代码块"]))
    if comment:
        issues.append((comment, "待核实", ["未闭合注释"]))
    if not issues:
        return
    rows = [f"AGENTS.md:{n} {kind} · {'、'.join(terms)} · {ADVICE[kind]}" for n, kind, terms in issues]
    if any(kind not in ("说明引用", "项目扩展") for _, kind, _ in issues):
        raise ValueError("项目入口检查未通过，未写入\n" + "\n".join(rows) +
                         "\n迁移方案（只读）\n1. 备份原规则，逐项保留项目约束、历史和授权边界。"
                         "\n2. 对上列旧入口拟定差异，只由官方托管段负责启动。未明确的规则先核实。"
                         "\n3. 用户确认具体差异后单独迁移，保留托管标记，重新预览、升级并运行 doctor。")
    print("\n".join(rows))
