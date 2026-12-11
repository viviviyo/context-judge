# context-judge

科研编辑中的 AI 特征语境判别 Skill：对脚本圈出的每个候选，结合原句、相邻段与章节功能，只输出“应修改/应保留”的二元判断、语境功能、逐字可回查依据与处理方向。

**v2：先判后查——候选清单优先，一条不漏；判断只给二选一；脚本可选，不因脚本报错少判候选。**

**不改写原文，不扩大候选范围；承担定义、方法顺序、适用条件、证据限定、结论边界、阴性结果的候选一律保留。**

## 快速开始

```bash
# 1. 抽取候选与上下文
python scripts/context_judge.py extract <输入目录或文件> --out workfile.json

# 2. 规则初判（只覆盖形式信号，必须逐条复核）
python scripts/context_judge.py judge workfile.json --out judgments.json

# 3. 校验覆盖、字段、逐字引文与误伤红线
python scripts/context_judge.py check workfile.json judgments.json --out check.md

# 4. 汇总 result.json / judgments.md / run-log.json
python scripts/context_judge.py bundle workfile.json judgments.json --outdir <输出目录>
```

自编演示：

```bash
python scripts/context_judge.py extract examples/demo/source.md --out examples/demo/candidates.json --case-id P01-DEMO
python scripts/context_judge.py judge examples/demo/candidates.json --out examples/demo/judgments.json
python scripts/context_judge.py check examples/demo/candidates.json examples/demo/judgments.json --out examples/demo/check.md
python scripts/context_judge.py bundle examples/demo/candidates.json examples/demo/judgments.json --outdir examples/demo
```

结果：14 条候选，应修改 6 条、应保留 8 条，`check` 报 0 错误 0 警告。详见 `examples/demo/notes.md`。

## 文件

| 路径 | 作用 |
| --- | --- |
| `SKILL.md` | 入口：平台契约、五步判别、优先级、字段、失败处理 |
| `assets/decision-table.md` | 语境功能判别表与三类易错候选 |
| `assets/judgment-template.json` | 单条判断的字段模板 |
| `assets/run-log-template.json` | 运行记录模板 |
| `assets/rubric-checklist.md` | 按 R1—R4 / S1—S4 的交付前自查 |
| `scripts/context_judge.py` | extract / judge / check / bundle 四个子命令 |
| `scripts/common.py` | 路径探测、容错读文件、逐字比对、result.json 写出 |
| `examples/demo/` | 自编 14 候选演示（输入、判断、校验、结果、说明） |
| `tests/test_context_judge.py` | 标准库 unittest |

## 输入支持

- `input.json` + `.docx`：标准库解析 `word/document.xml`，取黄色高亮 run 作为候选锚点；
- 只有 `.docx`：按高亮顺序编号；
- 只有 `input.json`：从正文与候选 `text` 定位；
- 纯文本：`[[ID]]` 标在候选句前，或 `[[ID]]…[[/ID]]` 圈定精确片段。

## 依赖

仅 Python 标准库（3.9+），无需第三方包，不联网。
