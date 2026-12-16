# 技能路由评测

## 文件

- `test-set-v1.jsonl`：先前冻结的 40 条中文用例（v1），标注期望 `skill`、可选 `expected_order_no` 和 `last_order_no` 上下文
- `dev-set-v2.jsonl`：v2 测试集草案，50 条，**全部为 `review_status=pending`，待人工复核，未冻结、未用于训练或调参**；在查看过其错误后，后续应作为 dev/开发集使用
- `test-set-v3.jsonl`：**已冻结的 v3 测试集**，95 条（含 15 条网上离谱客服提问改编的鲁棒性用例），全部 `review_status=reviewed`；冻结清单与 SHA256 见 `test-set-v3.manifest.json`。冻结前未用于训练，也未被模型评测
- `test-set-v3.manifest.json`：v3 冻结清单（行数、标签分布、SHA256、冻结时间）
- `schema_v2.json`：v2/v3 用例 JSON Schema
- `validate_dataset.py`：数据格式、重复、跨切分相似度与 `template_group` 泄漏检查
- `run_eval.py`：支持 `rules`、`local_llm`、`local_llm_fallback` 三种路由
- `results/`：每组路由的逐条预测与汇总指标

## 指标

| 指标 | 含义 |
|---|---|
| Skill accuracy | 四类技能或 `null` 是否与期望完全一致 |
| Order-no accuracy | 显式出现订单号的 3 条用例中，抽取结果是否正确 |
| Parse errors | 模型输出无法解析为合法 JSON 或出现未知 skill 的次数 |

当前结果只覆盖**路由**，不衡量最终回复的准确性、工具执行成功率或用户满意度。

## 当前结果（40 条用例）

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
- 冻结前未用于训练、未查看模型错误；冻结后用于最终统一评测，但**未用于训练或调参**
- 校验命令（同时与训练集、验证集、v2 dev 和旧 v1 测试集对比）：

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\validate_dataset.py `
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
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\validate_dataset.py `
  --train training\data\routing_train.jsonl `
  --dev training\data\routing_val.jsonl `
  --test eval\dev-set-v2.jsonl
```

检查结果：**0 errors**。警告包括：
- 50 条 v2 dev 草案仍为 `pending`；
- 同一追问句在不同 `last_order_no` 上下文下重复出现在同一集合内（按模板组切分后允许，模型需要学习上下文差异）。

该检查还实际发现了旧版训练/验证数据按行随机切分造成的模板泄漏，并促使 `training/make_routing_data.py` 改为按 `template_group` 分组切分（当前 537 train / 53 dev，其中 need_clarify=true 为 train 39 / val 0）。此外，它发现了 v2 草案中的 `1+1 等于几` 与训练集重复，该条已替换。

## 复现

```powershell
# 规则基线
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router rules

# 原始本地模型
$env:HF_HUB_OFFLINE='1'
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base

# 微调适配器（v4，补充口语化客服数据后重训）
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base --adapter-dir training\outputs\LoRA-adapter-v4 --run-name qwen_lora_v4
```
