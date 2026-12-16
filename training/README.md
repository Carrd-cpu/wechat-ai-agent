# 技能路由 SFT / QLoRA 实验

目标：把技能路由和订单号抽取从关键词规则升级为可训练、可评测的小模型任务。
本目录只做 **JSON 路由**（输出 `skill`、`order_no`、`need_clarify`），不含客服回复生成。

## 数据

- `make_routing_data.py`：模板合成的训练/验证数据，**不是人工标注数据集**
- `data/routing_train.jsonl`：293 条
- `data/routing_val.jsonl`：30 条
- 与 `eval/cases.jsonl` 无完全相同的输入文本，但不代表任务分布独立
- 重新生成：

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe training\make_routing_data.py
```

## 训练配置（v1）

- 基础模型：`Qwen/Qwen3-1.7B`，本地路径 `G:\AI\models\Qwen3-1.7B`
- 4-bit NF4 QLoRA，`r=16`，`lora_alpha=32`，`lora_dropout=0.05`
- 目标模块：`q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj`
- 训练：2 epochs，293 条样本，`gradient_accumulation=8`，`max_length=512`，`lr=2e-4`
- 结果：74 个优化步、586 个 micro-step、耗时约 337 秒、峰值显存约 **3.14 GiB**
- 可训练参数：17,432,576（约 1.00%）
- 适配器输出：`training/outputs/qwen3_1.7b_lora_v1/`（约 70 MB，未提交 Git）

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe training\train_qlora.py `
  --model-dir G:\AI\models\Qwen3-1.7B `
  --train-file training\data\routing_train.jsonl `
  --output-dir training\outputs\qwen3_1.7b_lora_v1 `
  --epochs 2 --max-length 512
```

## 评测

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py `
  --router local_llm `
  --model-dir G:\AI\models\Qwen3-1.7B `
  --adapter-dir training\outputs\qwen3_1.7b_lora_v1 `
  --run-name qwen_lora_v1
```

## 重要限制

1. 训练数据由模板合成，分布与测试集接近；100% 的评测结果说明流程和拟合能力，**不能证明泛化能力**。
2. 测试集只有 40 条，单人标注，统计上不稳定；下一步应扩充到 150～300 条以上并做独立标注与难度分层。
3. 目前还没有与原始模型做统计显著性检验，也没有多随机种子重复训练。
4. 当前评测是单轮输入 + 可选 `last_order_no` 上下文，没有覆盖完整多轮对话、工具执行结果校验和客服回复质量。
5. 训练数据与测试集文本不重复，但都由类似模板构成；在对外汇报时应明确标注“template-based synthetic pilot”。
