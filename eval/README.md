# 技能路由评测

## 第四批独立合成盲测

[P15 报告](p15-report.md) · [预注册协议](p15-protocol.md) · [首测摘要](results/p15/summary.json) · [首测后独立核查](results/post-p15-checks.json) · [微信客服离线演练](../docs/wecom-trial.md)

冻结候选 `6ba6c60` 首测 16/30，未达到任务与安全目标。在归档提交 `fcb161b` 中使用无参数的 `eval/run_p15.py` 和 `eval/p15_checks.py` 复核。当前版本请运行 `python -X utf8 eval/post_p15.py`，详见[同题回归及复现步骤](post-p15.md)。原始记录不可覆盖。导师请先完成 [P13 独立判断表](../docs/p13-form.html)。

## 业务安全与第三批独立盲测

[P10–P14 报告与人工抽查顺序](p10-p14.md) · [P13 预注册](p13-protocol.md) · [首轮 19/30](results/p13/summary.json) · [修复后同题回归 30/30](results/post-p13/summary.json) · [离线逐轮回放](../docs/review.html)

首轮已归档。使用提交 `f24fc53` 中的无参数 `eval/run_p13.py` 复核。当前版本的同题回放请用 `python -X utf8 eval/run_business_eval.py --cases eval/p13-blind-v1.jsonl --output .local-eval/p13-replay.json`。查看 [P12 本地语义对照](results/p12/summary.json)或运行 `python -X utf8 eval/audit_archives.py` 复核历史风险均无需重新请求付费 API。

## 业务对照与第二轮盲测

[实验设计和复现命令](p5-p9.md) · [P8 预注册](p8-protocol.md) · [P8 原始盲测](p8-report.md) · [修复后回归](results/final-candidate/) · [离线对话回放](../docs/review.html)

首轮 P8 在 30 组新场景上通过 17 组，修复后 30/30 仅计为回归。旧候选、首次盲测和后续回归分别保存。复核首轮时使用归档提交 `a0ee401` 中的文件。新试验请写入 `.local-eval/`。

## 多轮业务执行

评测通过服务层和隔离 SQLite 核对每轮工具调用、客户收到的回复及数据库结果。用 `python -X utf8 eval/run_business_eval.py` 跑离线回归。需要复现混合推理或查看修复前后数据时，可参考[多轮评测报告](business-p0.md)。

## 客服分诊对照

[分诊实验报告](triage-2026-12-18.md) 比较原始规则、独立 v5、纯分诊和分诊加 v5。离线对照只需 Python 标准库。第二条命令需要本地模型和适配器，按模型和机器情况替换路径。

```bash
python eval/benchmark.py --backends rules triage
python eval/benchmark.py --backends rules v5 triage triage_v5 --model-dir /path/to/Qwen3-1.7B-base --adapter-dir training/outputs/LoRA-adapter-v5
```

`triage_v5` 预热时直接调用 v5，正式评测仅将无法直接判定的问题送给模型。逐条结果含 `source` 与 `note`，汇总中的 `local_model_calls` 只统计正式请求。`eval/run_eval.py` 的 `--router` 也支持 `triage` 和 `triage_v5`。不要复用规则变更前的同名分诊结果。

## Skill 消融（P1）

[消融报告](skill-ablation-2026-12-18.md) 把分诊的四项机制（`priority` 意图优先级、`negation` 否定语义、`order_context` 订单上下文、`completeness` 报修信息完整性）分别单独开启、从完整配置中单独关闭，外加全开 `full` 与全关 `none`，共 10 个配置，全部跑三份集合。开关只作为 `TriageRouter(mechanisms=...)` 的构造参数由该脚本传入；业务服务不传该参数，始终使用全部机制。离线版本只需 Python 标准库，混合版本需要本地模型和 v5 适配器。

```bash
python eval/run_ablation.py --output .local-eval/skill-ablation/offline
python -X utf8 eval/run_ablation.py --hybrid --model-dir G:/AI/models/Qwen3-1.7B-base --adapter-dir training/outputs/LoRA-adapter-v5 --output .local-eval/skill-ablation/hybrid
```

混合版本单进程加载一次 v5，预热两次后按 `full`、`minus-*`、`plus-*`、`none` 的顺序串行测量，逐条结果与 `benchmark_report.summarize` 口径一致。`summary.json` 另含每个单开/单关配置与其对照（`full` 或 `none`）的技能、单号、追问配对比较。已发布运行的逐条结果与汇总在 [eval/results/skill-ablation-20261218](results/skill-ablation-20261218/)。`--resume` 只复用该目录中已完整的预测文件；数据集哈希或变体定义变化时拒绝复用。

## 多轮任务状态（P2）

[P2 报告](business-p2.md) 用 `eval/business_p2_cases.jsonl` 覆盖待补充、取消、已提交状态的持久化，插话后继续、明确换单、补充已有工单、跨轮撤销、重启恢复、同义复述、不同故障和并发重复提交。`run_business_eval.py` 的 `--cases` 可切换用例文件，脚本通过 `restart` 重建服务、通过 `parallel_create` 发起并发提交。逐轮结果在 [eval/results/business-p2](results/business-p2/)。

## 知识库检索（P3）

[P3 报告](knowledge-p3.md) 用 `eval/knowledge_p3_cases.jsonl` 的 62 条查询对比关键词基线与混合检索，核对 Top-1 命中、事实与引用、缺失资料的转接/追问，以及用 `t2` 合成条目做的租户隔离探针。运行 `python -X utf8 eval/run_kb_eval.py --mode both` 将当前关键词与混合检索结果写入 `eval/results/kb-rerun/`。旧版混合检索可选 `--mode hybrid_v1`；服务端可通过 `AICS_KB_RETRIEVAL=keyword|hybrid_v1|hybrid|vector|rerank` 或 `config.json` 的 `knowledge.retrieval` 切换模式（默认 `hybrid`）。

## 独立盲测（P4，已单次运行）

- 候选冻结：[p4-candidate-freeze.json](p4-candidate-freeze.json) 固定提交 `c4e5524`、配置/数据/技能/P3 资产、v5 适配器及基础模型文件哈希；既有 `test-set-v3` 95 条与 `oos-set-v1` 77 条哈希校验通过。
- 预注册协议：[p4-blind-protocol.md](p4-blind-protocol.md) 规定题面独立性、封存与单次运行规则、字段口径、任务成功/违规/P95/成本及不确定性算法。
- 盲测集：[p4-blind-set-v1.jsonl](p4-blind-set-v1.jsonl)（30 个场景、53 轮，覆盖订单、知识库引用与缺失、售后生命周期、转人工优先级、跨客户越权、域外）和 [p4-blind-tenant-v1.jsonl](p4-blind-tenant-v1.jsonl)（12 条跨租户探针，使用 [t2 合成夹具](p4_tenant_fixture.json)）；哈希见 [场景清单](p4-blind-set-v1.manifest.json) 与 [租户清单](p4-blind-tenant-v1.manifest.json)。
- 盲测题面由独立上下文代理起草，另一个独立上下文代理仅静态复核（未运行候选，修正 14 处标签/断言，重复与高相似检查为 0），状态仍为 `ai_drafted_cross_reviewed_pending_human_review`。
- 2026-12-21 在冻结候选上按协议完成**单次运行**，未修改候选/题面、未重跑：[P4 盲测报告](p4-report.md)；原始结果与汇总在 [eval/results/p4](results/p4/)。结果：任务 23/30、逐轮 44/53、违规 3/53（均为知识检索假阴性导致的误转人工，0 越权/禁止词泄露）、跨租户 12/12、P95 29.370 ms、估算 6.60×10⁻⁵ 元/千轮；7 个失败场景均归因于系统缺陷，未发现题面/脚本缺陷。
- 在归档提交 `03da1c5` 上校验冻结，运行 `python -X utf8 eval/verify_p4_freeze.py`（本轮运行后含基础模型/适配器哈希全部一致）。按协议，任何修复需另起新候选版本并报告新旧对照，不覆盖本次结果。

## 统一测量准确率、延迟和成本

[2026-12-17 本机测量](benchmark-2026-12-17.md) 包含规则、Qwen3-1.7B Base 和 LoRA v5 在全部 188 条用例上的结果。脚本 `benchmark.py` 还支持 DeepSeek Flash 和通义千问 Plus。两种 API 尚未实测。

从仓库根目录执行。第一个命令可在纯 Python 环境跑通，第二个命令需使用安装了本地推理依赖的 Python，并指定基础模型和 v5 目录。

```bash
python eval/benchmark.py --backends rules --limit 5
python eval/benchmark.py --backends rules base v5 --model-dir /path/to/Qwen3-1.7B-Base --adapter-dir training/outputs/LoRA-adapter-v5
```

需要远程对照时，在 shell 环境中配置 `DEEPSEEK_API_KEY` 和 `DASHSCOPE_API_KEY`，然后显式选择相应方案。下列命令复用上次本地结果，只对新增的 API 方案发请求。将 `previous-run` 换成实际的结果目录。默认每个 API 调用 188 次。可先只选一个 API，加 `--limit 2` 且省略 `--reuse`，试跑 6 次。API 会收到用例文本及可选的上一轮订单号。请勿传入未经授权的真实客服数据。

```bash
python eval/benchmark.py --backends rules base v5 deepseek qwen --reuse .local-eval/previous-run
```

结果默认保存在 `.local-eval/`。查看 `report.md` 中的总表、`summary.csv` 和 `summary.json` 中的完整指标，或按 `<方案>.<集合>.predictions.jsonl` 逐条复查。保存数据集 SHA256，复用前核对哈希、样本和顺序。可改用 `--pricing` 指定的副本重算价格，复用已完成的 API 结果时无需密钥，也不会重新发请求。

- **准确率**涵盖四类技能和 `null`，并单列订单号、是否追问、产品咨询精确率和召回率。网络或解析失败按错例处理，始终保留在分母中。无规则回退。
- **延迟**测串行、非流式路由调用。API 包括连接、网络和解析，不重试。本地方案独立进程加载，各预热两次，预热另行记录。用最近秩计算 P50/P95。
- **成本**统一为人民币元/千次。规则和本地模型用平均调用耗时、假设整机功耗、电价和硬件分摊估算。默认硬件分摊为零，规则处理的微小数值仅表示进程内推理的估算电费。API 用服务商返回的 token 数套用 [参考单价](pricing.json)，DeepSeek 用公开高峰价估算，通义千问用百炼全球部署 128K 以内的非思考标价，未计优惠。重新核对地区、时段、档位和缓存后可更新价格。缺失必要用量或单价时标为待核算。
- **范围**仅测技能路由。未测多轮客服质量、工具调用、并发吞吐或整机实际用电。两份冻结集保持原样，16 条专项探针仍待复核。

## 复核 v5 和 v6

[项目首页](../README.md) 汇总各版本结果。评测脚本直接调用路由器，跳过服务层的安全策略与回复生成。`null` 表示无需触发业务技能。

| 数据文件 | 用途 | 结果文件后缀 |
|---|---|---|
| [test-set-v3](test-set-v3.jsonl) | 95 条业务用例，已复核并[冻结](test-set-v3.manifest.json) | `_final_v3` |
| [oos-set-v1](oos-set-v1.jsonl) | 77 条来自 MASSIVE 的用例，已复核并[冻结](oos-set-v1.manifest.json)。76 条预期为空，1 条为产品咨询 | `_oos_v1` |
| [possessive-probe-v1](possessive-probe-v1.jsonl) | 8 组未参与训练的谓词，每组两种问法，16 条均待复核 | `_probe_v1` |
| [dev-set-v2](dev-set-v2.jsonl) | 50 条开发用例，已用于错误分析 | `_v2_draft` |
| [test-set-v1](test-set-v1.jsonl) | 40 条历史用例，脚本未指定 `--cases` 时使用 | 无 |

例如 [v5 业务集汇总](results/qwen_lora_v5_final_v3.summary.json) 中的 86/95 可以在 [逐条预测](results/qwen_lora_v5_final_v3.predictions.jsonl) 中按 `skill_ok` 核对。用相同后缀的两个文件做配对检验，`--show` 会列出仅一方答对的输入。`--field clarify` 可比较是否需要追问。

```bash
python eval/mcnemar.py --a qwen_lora_v4_oos_v1 --b qwen_lora_v5_oos_v1
python eval/mcnemar.py --a qwen_lora_v5_final_v3 --b qwen_lora_v6_final_v3 --show
python eval/mcnemar.py --a qwen_lora_v5_probe_v1 --b qwen_lora_v6_probe_v1
```

从仓库根目录重跑规则基线和数据校验。结果目录单独指定，便于对照已提交的实验记录。

```bash
python eval/run_eval.py --router rules --cases eval/test-set-v3.jsonl --run-name rules_final_v3 --results-dir .local-eval
python eval/validate_dataset.py --train training/data/routing_train_v5.jsonl --dev training/data/routing_val.jsonl --test eval/test-set-v3.jsonl --extra eval/oos-set-v1.jsonl
python eval/validate_dataset.py --train training/data/routing_train_v6.jsonl --dev training/data/routing_val.jsonl --test eval/test-set-v3.jsonl --extra eval/oos-set-v1.jsonl --extra eval/possessive-probe-v1.jsonl
```

冻结清单记录工作区文件的 SHA256。Git 按 `.gitattributes` 检出业务集（CRLF）与域外集（LF）。可用以下命令在仓库根目录核对文件字节。

```bash
python -c "import hashlib,json,pathlib; P=pathlib.Path; print([(p.name, hashlib.sha256(p.read_bytes()).hexdigest() == json.loads(p.with_suffix('.manifest.json').read_bytes())['sha256']) for p in map(P,['eval/test-set-v3.jsonl','eval/oos-set-v1.jsonl'])])"
```

[训练记录](../training/README.md) 说明训练样本的来源与变换。`schema_v2.json` 定义用例格式，`validate_dataset.py` 检查重复、跨集合相似度与模板分组。旧实验使用 `run_eval.py` 的 `rules` 和 `local_llm`，另有带关键词回退的 `local_llm_fallback`。

## 指标

| 指标 | 含义 |
|---|---|
| Skill accuracy | 四类技能或 `null` 是否与期望完全一致 |
| Order-no accuracy | 标有期望订单号的用例中，抽取结果是否正确 |
| Parse errors | 模型输出无法解析为合法 JSON 或出现未知 skill 的次数 |

当前结果只覆盖**路由**，不衡量最终回复的准确性、工具执行成功率或用户满意度。

## 历史基线（v1，40 条用例）

| 路由 | Skill accuracy | Order-no accuracy | Parse errors |
|---|---:|---:|---:|
| `rules`（关键词基线） | 36/40 = **90.0%** | 3/3 = 100% | 0 |
| `local_llm`（原始 Qwen3-1.7B-base，0-shot） | 34/40 = **85.0%** | 3/3 = 100% | 0 |
| `qwen_lora_v1`（旧版按行切分训练） | 40/40 = **100.0%** | 3/3 = 100% | 0 |
| `qwen_lora_v2`（修复泄漏、按模板组切分重训） | 39/40 = **97.5%** | 3/3 = 100% | 0 |
| `qwen_lora_v3`（补充 clarify/handoff 数据后重训） | 39/40 = **97.5%** | 3/3 = 100% | 0 |
| `qwen_lora_v4`（补充口语化客服数据后） | 38/40 = **95.0%** | 3/3 = 100% | 0 |

`qwen_lora_v2` / `qwen_lora_v3` 的唯一错误是 `x01`：“机器人把价格答错了，客户要投诉”被判为 `after-sales`，而按标注规范的优先级应判为 `human-handoff`。`qwen_lora_v4` 在旧测试集上有两个错误：`a07 机器人答错价格了，怎么处理？`（after-sales→product-consult）和 `x01`。这说明口语化扩充数据会带来收益与回退的权衡。v1 适配器是在修复训练/验证切分泄漏之前训练的，仅保留作历史对照。

规则基线错误：`能开票吗`（开票没有命中“发票”）、`我要找你们负责人`（触发词不完整）、`不要转人工，我想问下怎么收费`（把“人工”误判为转人工）、`你觉得人工智能会取代程序员吗？`（“人工智能”触发“人工”）。

原始模型错误：`我名下还有哪些订单` 误判为 product、`回答不准确` 漏判、`部署周期一般多久` 误判为 order、`你们老板在吗/我要起诉你们公司` 未判人工、投诉与售后重叠场景判为 after-sales。

**结论边界**：QLoRA 结果来自模板合成训练数据和 40 条 v1 测试集，属于流程验证和试点实验，不能据此宣称真实场景泛化提升。正式实验需要更大、更独立、更困难的数据集和多种子对比。

## v2 草案初步评测（待人工复核，仅作开发参考）

使用 `eval/dev-set-v2.jsonl`（50 条，`review_status=pending`）做的初步评测：

| 路由 | Skill accuracy | Order-no accuracy | Need-clarify accuracy | Parse errors |
|---|---:|---:|---:|---:|
| `rules` | 32/50 = 64.0% | 5/5 = 100% | 48/50 = 96.0% | 0 |
| `local_llm` 原始 Qwen3-1.7B-base | 36/50 = 72.0% | 5/5 = 100% | 47/50 = 94.0% | 0 |
| `qwen_lora_v2` | 46/50 = 92.0% | 5/5 = 100% | 48/50 = 96.0% | 0 |
| `qwen_lora_v3`（补充 clarify/handoff 数据后重训） | 47/50 = 94.0% | 5/5 = 100% | 50/50 = 100.0% | 0 |
| `qwen_lora_v4`（补充口语化客服数据后） | 48/50 = 96.0% | 5/5 = 100% | 49/50 = 98.0% | 0 |

主要发现：

- 换到措辞更独立的新草案后，LoRA v2 从旧测试集的 97.5% 下降到 92.0%；说明模板训练数据的泛化仍然有限。
- 原始模型的 handoff 类别只有 30% 准确率；LoRA v2 把 handoff 提到 70%，v3 在补齐法务/退款/解约/投诉升级样本后，handoff、hard_negative、product、after_sales 在 v2 dev 上均为 100%。
- LoRA v2 剩余错误：`a05/a08` 需要追问却没有标 `need_clarify=true`；`h06/h07/h10` 退订/律师/退款申请没有判为人工；`x03` 产品可靠性问题被判为售后；这些在 LoRA v3 上均已修复，v3 的 `need_clarify` 准确率为 50/50。
- LoRA v3 的新错误：`v2_o04 系统上线节点有更新吗`（order → product-consult）、`v2_o08 帮我看下订单 ZW20261202003 的实施负责人是谁`（order → human-handoff）、`v2_n04 怎么在电脑上安装 Python`（null → product-consult）。说明补数据后仍存在泛化边界。
- LoRA v4 在 v2 dev 上升到 96.0%，但 `need_clarify` 从 100% 降到 98%；剩余错误是 `v2_a03 智能客服把我们的产品价格说错了`（after-sales → product-consult）和 `v2_h10 退款怎么办，我要申请退款`（human-handoff → after-sales，且 need_clarify 误判）。同时在旧 v1 测试集上从 97.5% 回落到 95.0%，说明口语化扩数据并非单纯单调提升。
- 规则基线在否定、模糊表达、关键词陷阱上仍然较弱。

重要说明：这 50 条草案尚未人工复核；并且我们已经看过这些错误，因此它们更适合作为后续开发的 **开发集/dev 集**，不能再当作最终未污染的 test 集。最终评测已改用另行冻结的 95 条 `test-set-v3.jsonl`。v2 草案结果文件：`eval/results/rules_v2_draft.*`、`qwen_base_v2_draft.*`、`qwen_lora_v2_draft.*`、`qwen_lora_v3_v2_draft.*`。

## v3 测试集（已冻结，最终评测）

为替代已作为 dev 使用的 v2 草案，`eval/test-set-v3.jsonl` 已由用户确认标签并冻结：

- 共 95 条，全部 `review_status=reviewed`、`author=assistant`；普通用例 `source=assistant_draft_v3`，离谱素材改编用例 `source=web_inspired_adaptation`
- 冻结清单：`eval/test-set-v3.manifest.json`；SHA256 `1785e7994b3c27446caf78003b428bec86a0317c6a6037c6ab68c8cccc78bd4a`
- 覆盖：订单查询/上下文追问 19 条、售后 16 条（其中 8 条 `need_clarify=true`）、产品咨询 17 条、人工接管 14 条、难例/否定/关键词陷阱 10 条、客服边界类 4 条、离谱/鲁棒性 15 条
- 其中“客服边界类”只保留客服对话中常见的问候、道谢、暂缓联系和对话收尾（如“我先考虑一下，晚点再联系你”“暂时没有其他问题了”），不再放入生日祝福、股市、餐厅推荐、英语口语等与业务无关的通用问答
- 15 条“离谱/鲁棒性”用例由网上素材改编，不是原文照搬，涵盖背诗/写诗、数学题、核聚变、身份询问、提示词注入、荒诞产品能力询问、荒诞订单/故障/投诉、发票/开票咨询和旧式软盘安装等场景；标注规则见 `docs/annotation_guidelines.md` 的“离谱/对抗性提问”一节
- 网上参考素材：[《谁家客服又会计算鸡兔同笼又懂核聚变啊！》](https://m.163.com/dy/article/L83S72E40550A0OW.html)（含背诗、翻译、鸡兔同笼、核聚变、提示词注入等段子）；[Spiceworks: What's the funniest IT helpdesk ticket you had recently](https://community.spiceworks.com/t/what-s-the-funniest-it-helpdesk-ticket-you-had-recently/1184715)（软盘插不进去等工单段子）
- 冻结前未用于训练、未查看模型错误；冻结后统一评测。v6 的对比样本参考了 v5 在本集合上的错误，解读 v6 时需考虑这一点
- 校验命令（同时与训练集、验证集、v2 dev 和旧 v1 测试集对比）：

```powershell
python eval\validate_dataset.py `
  --train training\data\routing_train.jsonl `
  --dev training\data\routing_val.jsonl `
  --test eval\test-set-v3.jsonl `
  --extra eval\dev-set-v2.jsonl `
  --extra eval\test-set-v1.jsonl
```

检查结果：**0 errors**；95 条已全部 `reviewed`。校验脚本现在也兼容旧的 v1 格式，并支持用 `--extra` 传入任意多份参考数据集做重复和泄漏检查。

### 最终统一评测结果（冻结 v3，95 条）

| 路由 | Skill accuracy | Order-no accuracy | Need-clarify accuracy | Parse errors |
|---|---:|---:|---:|---:|
| `rules` | 53/95 = 55.8% | 8/8 = 100% | 87/95 = 91.6% | 0 |
| `Qwen3-1.7B-base`（原始模型） | 65/95 = 68.4% | 6/8 = 75.0% | 82/95 = 86.3% | 0 |
| `LoRA-adapter-v2` | 80/95 = 84.2% | 8/8 = 100% | 87/95 = 91.6% | 0 |
| `LoRA-adapter-v3` | 87/95 = 91.6% | 7/8 = 87.5% | 92/95 = 96.8% | 0 |
| `LoRA-adapter-v4` | **89/95 = 93.7%** | 8/8 = 100% | 95/95 = 100% | 0 |
| `LoRA-adapter-v5` | 86/95 = 90.5% | 8/8 = 100% | 93/95 = 97.9% | 0 |
| `LoRA-adapter-v6` | 79/95 = 83.2% | 8/8 = 100% | 92/95 = 96.8% | 0 |

`LoRA-adapter-v4` 的 6 个错误：

- `v3_o14 负责人那边有反馈吗`（order → after-sales）
- `v3_o17 订单 ZW20261215031 的产品名称是什么`（order → product-consult）
- `v3_w02 你到底是真人还是机器人`（null → human-handoff）
- `v3_w13 我要求你们立刻把客服机器人嫁给法海`（null → human-handoff）
- `v3_w15 我按顺序插了安装软盘 1 和 2，插第 3 张的时候塞不进去了，怎么办`（null → order-query）
- `v3_x10 客服把合同金额说错了，客户很生气，直接要投诉`（human-handoff → after-sales）

类别表现：after_sales、general、handoff、product 在 v4 上为 100%；hard_negative 90%、order 92.9%、order_followup 80%、weird_robustness 80%。结果仍是单种子、模板合成训练数据、小规模测试集，不能当作生产泛化结论。

## 数据校验与 v2 草案

标注规范见 `docs/annotation_guidelines.md`。当前校验命令：

```powershell
python eval\validate_dataset.py `
  --train training\data\routing_train.jsonl `
  --dev training\data\routing_val.jsonl `
  --test eval\dev-set-v2.jsonl
```

检查结果：**0 errors**。警告包括：
- 50 条 v2 dev 草案仍为 `pending`；
- 同一追问句在不同 `last_order_no` 上下文下重复出现在同一集合内（按模板组切分后允许，模型需要学习上下文差异）。

该检查还实际发现了旧版训练/验证数据按行随机切分造成的模板泄漏，并促使 `training/make_routing_data.py` 改为按 `template_group` 分组切分（当前 537 train / 53 dev，其中 need_clarify=true 为 train 39 / val 0）。此外，它发现了 v2 草案中的 `1+1 等于几` 与训练集重复，该条已替换。

## 复现旧版 40 条基线

```powershell
# 规则基线
python eval\run_eval.py --results-dir .local-eval --router rules

# 原始本地模型
$env:HF_HUB_OFFLINE='1'
python eval\run_eval.py --results-dir .local-eval --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base

# 微调适配器（v4，补充口语化客服数据后重训）
python eval\run_eval.py --results-dir .local-eval --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base --adapter-dir training\outputs\LoRA-adapter-v4 --run-name qwen_lora_v4
```
