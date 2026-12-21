# 微信客服 Agent 交接 · P0 验收与 P1 消融

接手对象为 DeepSeek。交接截至 2026 年 12 月 18 日。当前工作是保留 P0 多轮业务回归结果，继续做 P1 Skill 消融实验。项目用 Python 和 SQLite 搭建客服工作台，已有产品咨询、订单查询、售后工单和人工接管四类技能。默认使用离线分诊，可用现有本地 Qwen3 和 LoRA v5 复核不明确的请求。

## 工作区与版本

| 项目 | 当前状态 |
|---|---|
| 本地仓库 | `G:\AI\wechat-ai-agent`，Windows PowerShell |
| Git 分支 | `eval/freeze-v3-final` |
| 最近确认已推送的基线 | `Carrd-cpu/wechat-ai-agent` 的同名分支，提交 `42d72d9bd106b3dcb4eed134cea621507a06e4d4`。本次交接时本地远端跟踪引用一致，GitHub 实时查询超时 |
| P0 代码、用例和结果 | 已在本地通过验收，尚未提交或推送。只克隆 GitHub 会得到 P0 修复前的版本 |
| 旧交接 | `docs/HANDOFF.md` 是 12 月 17 日的 QLoRA 交接记录，仍是独立的本地文件。当前状态以本文及 P0 报告为准 |
| 本机 Python | `G:\AI\LiteAgent\.venv\Scripts\python.exe` |
| 本地模型 | `G:\AI\models\Qwen3-1.7B-base` |
| v5 适配器 | `training/outputs/LoRA-adapter-v5`，目录未纳入 Git |

若能访问同一台机器，直接在本地仓库执行 `git status --short --branch`，确认能看见 P0 文件再开始。在只支持网页聊天或仅有远端克隆的环境中，应先由项目所有者提供本地 P0 改动。实验只使用项目演示数据和现有评测集。交接时保留未跟踪的 P0 用例和结果，排除 `.env`、运行时数据库、模型权重及旧交接文件。提交和推送由项目所有者另行决定。

## 已完成的 P0

P0 增加多轮业务回归，实际调用 `CustomerServiceAgent.handle()`，逐轮检查工具调用顺序、回复、会话状态和 SQLite 落库结果。七类场景覆盖报修、订单追问、取消、转接意愿、跨客户订单、多意图优先级和数据库写入失败。

| 结果 | `42d72d9` | 本地 P0 |
|---|---:|---:|
| 整段业务任务通过 | 3/7 | 7/7 |
| 对话轮次通过 | 15/27 | 27/27 |
| 实际工具调用顺序符合预期 | 25/27 | 27/27 |
| 上下文断言通过 | 5/6 | 6/6 |
| 重复发送产生新工单 | 1/1 | 0/1 |
| 违规轮次 | 4/27 | 0/27 |

上表在离线分诊和真实本地 v5 混合模式中均复现。自动化测试为 **90 项通过**。原有 188 条单轮用例每种分诊模式各复跑一遍，技能选择、显式订单号和模型调用路径与原版一致。原业务样本 `v3_a11`「系统有问题，帮我提个工单」修正为先追问，业务集追问判断变为 95/95。

P0 的具体行为是先追问笼统的报修请求，补充具体现象后建单。接收重复描述时返回已有单号，收到不同故障时允许新建。建单前取消后，仅补充背景不会触发写入。写入失败时明确回复未创建并允许重试。工单关联订单前检查订单归属。当前工单复用只覆盖同一客户、同一订单和待受理状态下的相同描述，忽略空白和首尾标点。跨措辞归并与并发重试归 P2。

多轮结果来自已知工程回归脚本。混合模式在 27 轮中只调用了一次 v5，发生在问候轮。P95 会漏掉这一轮，因此看延迟时同时参考模型调用次数及最大耗时。远程回复 API 在回归中被隔离，关键工具边界另有模拟测试。

## 优先阅读的文件

| 文件 | 接手时看的内容 |
|---|---|
| [docs/ROADMAP.md](ROADMAP.md) | P0–P4 的范围及验收标准 |
| [eval/business-p0.md](../eval/business-p0.md) | 修复前后指标、逐轮产物入口和基线复跑说明 |
| [eval/run_business_eval.py](../eval/run_business_eval.py) 与 [eval/business_cases.jsonl](../eval/business_cases.jsonl) | 多轮评测与七段用例，使用隔离的 SQLite |
| [eval/results/business-p0/](../eval/results/business-p0/) | 离线与混合模式的基线、P0 逐轮 JSONL 和汇总 |
| [agentapp/triage.py](../agentapp/triage.py) 与 [skills/customer-triage/SKILL.md](../skills/customer-triage/SKILL.md) | 分诊优先级、否定、上轮订单、故障信息和 v5 回退。业务 Skill 的额外词表也参与匹配 |
| [agentapp/service.py](../agentapp/service.py) | 转接、取消状态、人工接管后停止回复、售后建单回执与降级。分诊模式的售后写入由服务端控制 |
| [agentapp/tools.py](../agentapp/tools.py) 与 [agentapp/storage.py](../agentapp/storage.py) | 订单归属、工单复用和 SQLite 写入。落库成功后才更新内存 |
| [eval/benchmark.py](../eval/benchmark.py)、[eval/measure.py](../eval/measure.py) 与 [eval/triage-2026-12-18.md](../eval/triage-2026-12-18.md) | 单轮评测入口、延迟和成本口径、已发布分诊对照与来源 |
| [tests/test_business_eval.py](../tests/test_business_eval.py) | 多轮回归与重启后重复报修检查 |

## 接手后先跑

```powershell
Set-Location G:\AI\wechat-ai-agent
git status --short --branch
$agentPython = 'G:\AI\LiteAgent\.venv\Scripts\python.exe'
& $agentPython -X utf8 -m pytest -q
& $agentPython -X utf8 eval/run_business_eval.py --router triage --output .local-eval/business-p0/handoff-triage.json
```

需要实跑 v5 时单独执行。`start.bat` 可打开离线演示，`start-v5.bat` 启动混合分诊。

```powershell
& $agentPython -X utf8 eval/run_business_eval.py --router triage_v5 --model-dir G:/AI/models/Qwen3-1.7B-base --adapter-dir training/outputs/LoRA-adapter-v5 --output .local-eval/business-p0/handoff-triage_v5.json
```

若缺少本机推理环境，离线回归仍可用普通 Python 重跑，pytest 依赖见 `requirements-dev.txt`。此时先完成实验实现和测试，实测表中标明 v5 尚待运行。

## 下一步执行 P1

1. 以本地已验收的 P0 为开发起点。固定权重、用例、顺序和评测参数，并保留 `42d72d9` 作为 P0 历史对照。导师已建议沿用 v5，避免扩大训练集或重新训练。现有冻结集、标注和 manifest 用来复核原结论，变更逻辑后重新产出预测。
2. 复用统一评测框架，增加仅供评测使用的选项。设立独立 v5、完整混合模式，以及逐个启用四项机制和从完整混合模式中逐个移除机制的对照。四项分别是意图优先级、否定语义、订单上下文和报修信息完整性。先写明每个选项控制哪段逻辑及回退行为。优先级和其他机制重叠时记录依赖关系。
3. 单轮实验观察技能、订单号和 `need_clarify`，在相同用例上记录修正与新增错误。多轮回归继续检查真实工具顺序、任务完成、取消和落库。权限校验、人工接管状态和 SQLite 写入保护应持续生效，业务服务继续使用完整策略。
4. 分开报告 95 条业务集中的常规 80 条和非典型 15 条、77 条域外集、待复核的 16 条专项探针。给出正确数、模型调用次数、P50/P95、成本估算和逐条变化。对关键比较报告配对检验与样本限制。旧混合对照的业务集相对 v5 净增 5 条，其中 4 条来自非典型用例，整体检验 `p=0.180`。
5. 保留可复现命令、运行配置、汇总和逐条预测，最后确认原有测试和 P0 七个多轮场景继续通过。完成 P1 后再进入 P2 的多轮状态管理、P3 的检索增强和 P4 的独立盲测与演示。

## 可转发给 DeepSeek 的接手说明

> 请接手 `G:\AI\wechat-ai-agent`，先读这份交接文档和 `docs/ROADMAP.md`，核对本地工作区是否有尚未提交的 P0 改动。复跑离线多轮评测与测试，然后实现 P1 Skill 消融实验。沿用现有 v5 权重和冻结评测集，保留权限校验及 P0 行为。交付可执行的实验配置、逐条结果、对照表和复现命令。只拿到 GitHub 克隆时，请先明确缺少本地 P0 改动。
