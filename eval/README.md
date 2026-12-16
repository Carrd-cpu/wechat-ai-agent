# 技能路由评测

## 文件

- `cases.jsonl`：冻结的 40 条中文用例，标注期望 `skill`、可选 `expected_order_no` 和 `last_order_no` 上下文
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
| `local_llm`（原始 Qwen3-1.7B，0-shot） | 34/40 = **85.0%** | 3/3 = 100% | 0 |
| `qwen_lora_v1`（模板合成数据微调） | 40/40 = **100.0%** | 3/3 = 100% | 0 |

规则基线错误：`能开票吗`（开票没有命中“发票”）、`我要找你们负责人`（触发词不完整）、`不要转人工，我想问下怎么收费`（把“人工”误判为转人工）、`你觉得人工智能会取代程序员吗？`（“人工智能”触发“人工”）。

原始模型错误：`我名下还有哪些订单` 误判为 product、`回答不准确` 漏判、`部署周期一般多久` 误判为 order、`你们老板在吗/我要起诉你们公司` 未判人工、投诉与售后重叠场景判为 after-sales。

**结论边界**：QLoRA 结果来自模板合成训练数据和 40 条冻结测试集，属于流程验证和试点实验，不能据此宣称真实场景泛化提升。正式实验需要更大、更独立、更困难的数据集和多种子对比。

## 复现

```powershell
# 规则基线
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router rules

# 原始本地模型
$env:HF_HUB_OFFLINE='1'
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router local_llm --model-dir G:\AI\models\Qwen3-1.7B

# 微调适配器
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router local_llm --model-dir G:\AI\models\Qwen3-1.7B --adapter-dir training\outputs\qwen3_1.7b_lora_v1 --run-name qwen_lora_v1
```
