# 技能路由 SFT / QLoRA 实验

目标：把技能路由和订单号抽取从关键词规则升级为可训练、可评测的小模型任务。
本目录只做 **JSON 路由**（输出 `skill`、`order_no`、`need_clarify`），不含客服回复生成。

## 数据

- `make_routing_data.py`：模板合成的训练/验证数据，**不是人工标注数据集**
- `data/routing_train.jsonl`：537 条
- `data/routing_val.jsonl`：53 条
- 每条数据带 `template_group`；训练/验证按 `template_group` 分组切分，同一个模板组不会跨集合
- 当前训练数据中 `need_clarify=true`：train 39 条、val 0 条
- 训练模板已补充：售后工单缺详情（clarify=true）、法务/退款/解约/投诉升级、产品可靠性与能力咨询、否定转人工变体，以及 v4 的口语化/短句/错别字风格客服表达
- 与 `eval/test-set-v1.jsonl`、`eval/dev-set-v2.jsonl`、`eval/test-set-v3.jsonl` 通过了重复/高相似/模板组泄漏检查（校验结果 0 errors）
- 说明：更早的 `LoRA-adapter-v1` 适配器是在修复前的按行随机切分（293 train / 30 dev）上训练的；
  该切分已被 `eval/validate_dataset.py` 发现有模板泄漏。`LoRA-adapter-v2`（290/33）和 `LoRA-adapter-v3`（366/44）是中间版本；
  当前应使用 `LoRA-adapter-v4`
- 重新生成：

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe training\make_routing_data.py
```

## 训练配置（v4，按组切分 + 口语化数据扩充）

- 基础模型：`Qwen/Qwen3-1.7B-base`，本地路径 `G:\AI\models\Qwen3-1.7B-base`
- 4-bit NF4 QLoRA，`r=16`，`lora_alpha=32`，`lora_dropout=0.05`
- 目标模块：`q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj`
- 训练：2 epochs，537 条样本，`gradient_accumulation=8`，`max_length=512`，`lr=2e-4`
- 结果：135 个优化步、1074 个 micro-step、耗时约 766 秒、峰值显存约 **3.14 GiB**
- 可训练参数：17,432,576（约 1.00%）
- 适配器输出：`training/outputs/LoRA-adapter-v4/`（约 70 MB，未提交 Git）

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe training\train_qlora.py `
  --model-dir G:\AI\models\Qwen3-1.7B-base `
  --train-file training\data\routing_train.jsonl `
  --output-dir training\outputs\LoRA-adapter-v4 `
  --epochs 2 --max-length 512
```

## 评测

```powershell
# 旧 40 条测试集
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py `
  --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base `
  --adapter-dir training\outputs\LoRA-adapter-v4 --run-name qwen_lora_v4

# v2 开发草案（已用于错误分析，不再是最终 test）
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py `
  --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base `
  --adapter-dir training\outputs\LoRA-adapter-v4 `
  --cases eval\dev-set-v2.jsonl --run-name qwen_lora_v4_v2_draft
```

当前结果：旧 40 条测试集 `qwen_lora_v4` 为 38/40 = 95.0%（a07 与 x01 两个错误）；v2 dev 草案为 48/50 = 96.0%，`need_clarify` 49/50 = 98.0%（v2_a03、v2_h10 两个错误）。`eval/test-set-v3.jsonl`（95 条）已冻结并完成最终统一评测：原始模型 65/95 = 68.4%，`LoRA-adapter-v4` 89/95 = 93.7%（`need_clarify` 95/95），为五组中最高；冻结前未用于训练。

口语化扩充带来了混合结果：v2 dev 从 94.0% 提升到 96.0%，但旧测试集从 97.5% 回落到 95.0%；不应仅凭单一分数宣称提升，需要在冻结的独立测试集上做最终对比。

## 重要限制

1. 训练数据由模板合成，分布与测试集接近；100% 的评测结果说明流程和拟合能力，**不能证明泛化能力**。
2. 旧版测试集只有 40 条，单人标注，统计上不稳定；`eval/dev-set-v2.jsonl` 有 50 条（已用于初步错误分析，作为 dev），`eval/test-set-v3.jsonl` 有 95 条已冻结的独立测试集（`review_status=reviewed`，含 15 条网上离谱客服提问改编的鲁棒性用例）；冻结前未用于训练。
3. 目前还没有与原始模型做统计显著性检验，也没有多随机种子重复训练。
4. 当前评测是单轮输入 + 可选 `last_order_no` 上下文，没有覆盖完整多轮对话、工具执行结果校验和客服回复质量。
5. 训练数据与旧测试集文本不重复，但都由类似模板构成；在对外汇报时应明确标注“template-based synthetic pilot”。
6. 数据切分检查：`eval/validate_dataset.py` 对 `routing_train.jsonl`、`routing_val.jsonl`、`eval/dev-set-v2.jsonl` 当前报告 0 errors；同一输入在不同上下文的重复仅作为 warning。
