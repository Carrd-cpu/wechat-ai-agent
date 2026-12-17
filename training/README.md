# 技能路由 SFT / QLoRA 实验

目标：把技能路由和订单号抽取从关键词规则升级为可训练、可评测的小模型任务。
本目录只做 **JSON 路由**（输出 `skill`、`order_no`、`need_clarify`），不含客服回复生成。

## 数据

- `make_routing_data.py`：模板合成的训练/验证数据，**不是人工标注数据集**
- `data/routing_train.jsonl`：537 条
- `data/routing_train_v5.jsonl`：665 条，在 537 条基础上混入 128 条 M1N1 外部 OOS 负样本（见下文「v5」小节）；
  原 `routing_train.jsonl` 未覆盖，`LoRA-adapter-v4` 仍然对应它
- `data/routing_train_v6.jsonl`：707 条 = v5 的 665 + 42 条所有格对比样本（见下文「v6」小节；v6 在两个冻结集合上点估计变差，当前不推荐使用）
- `data/routing_val.jsonl`：53 条
- 每条数据带 `template_group`；训练/验证按 `template_group` 分组切分，同一个模板组不会跨集合
- 当前训练数据中 `need_clarify=true`：train 39 条、val 0 条
- 训练模板已补充：售后工单缺详情（clarify=true）、法务/退款/解约/投诉升级、产品可靠性与能力咨询、否定转人工变体，以及 v4 的口语化/短句/错别字风格客服表达
- 与 `eval/test-set-v1.jsonl`、`eval/dev-set-v2.jsonl`、`eval/test-set-v3.jsonl` 通过了重复/高相似/模板组泄漏检查（校验结果 0 errors）
- 说明：更早的 `LoRA-adapter-v1` 适配器是在修复前的按行随机切分（293 train / 30 dev）上训练的；
  该切分已被 `eval/validate_dataset.py` 发现有模板泄漏。`LoRA-adapter-v2`（290/33）和 `LoRA-adapter-v3`（366/44）是中间版本；
  当前应使用 `LoRA-adapter-v5`（v4 在业务集合上点数更高但域外集错误率为 41.6%，见「v5」小节）
- 重新生成：

```powershell
python training\make_routing_data.py
```

## 训练配置（v4 至 v6）

下列命令从项目根目录执行。请先激活已安装 PyTorch（CUDA）、Transformers、PEFT、Accelerate 和 bitsandbytes 的 Python 环境，并将示例路径替换为本地 [Qwen3-1.7B-Base](https://huggingface.co/Qwen/Qwen3-1.7B-Base) 目录。每个版本均从同一基础模型独立训练，种子为 42。可直接使用仓库内的训练文件，跳过生成步骤。下面以 v4 为例，v5、v6 命令见各自小节。

- 基础模型：`Qwen/Qwen3-1.7B-base`，本地路径 `G:\AI\models\Qwen3-1.7B-base`
- 4-bit NF4 QLoRA，`r=16`，`lora_alpha=32`，`lora_dropout=0.05`
- 目标模块：`q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj`
- 训练：2 epochs，537 条样本，`gradient_accumulation=8`，`max_length=512`，`lr=2e-4`
- 结果：135 个优化步、1074 个 micro-step、耗时约 766 秒、峰值显存约 **3.14 GiB**
- 可训练参数：17,432,576（约 1.00%）
- 适配器输出：`training/outputs/LoRA-adapter-v4/`（约 70 MB，未提交 Git）

```powershell
python training\train_qlora.py `
  --model-dir G:\AI\models\Qwen3-1.7B-base `
  --train-file training\data\routing_train.jsonl `
  --output-dir training\outputs\LoRA-adapter-v4 `
  --epochs 2 --max-length 512
```

## v5：外部 OOS 负样本 + 冻结 OOS 评测集

v4 的 `null`（不属于四个技能的输入）只有 38/537 = 7.1%，且 `test-set-v3` 里只有 12 条 `expected_skill=null`，
无法验证"加了负样本之后拒答是否变好、有没有误路由"。v5 用公开数据集补齐这两块。

### 外部数据来源与许可

中文样本来自 FitzGerald 等人发布的 [Amazon MASSIVE](https://huggingface.co/datasets/AmazonScience/massive)（[论文](https://arxiv.org/abs/2204.08582)，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)），使用 [SetFit 中文场景分类版本](https://huggingface.co/datasets/SetFit/amazon_massive_scenario_zh-CN)。代码和数据中的 `M1N1` 是本项目沿用的来源标记。仓库内的相关文本经过筛选、去重、分层抽样和客服路由重标注。以上署名和许可适用于 v5/v6 训练文件、域外评测集与预测记录中来自 MASSIVE 的文本。

原始语料和中间候选池仅在重建数据时使用。需要重建时，请在独立副本中将上游 train、validation、test 三个划分按原顺序保存到 `training/data/external/massive_zh_{train,validation,test}.jsonl`。每行包含 `id`、`text` 和 `label_text`。生成命令会重写数据文件，复核现有结果时可直接使用 [评测指南](../eval/README.md) 中的命令。

- 脚本：`training/make_m1n1_negatives.py`（`--seed 20261216`，确定性输出）
- 文本分层：`unsafe`（命中业务词或单号正则，标 null 会是错的，丢弃）、`vague`（"查一下"这种有请求没主题的，丢弃）、
  `requesty`（像服务请求，hard negative）、`plain`（陈述/事实问句，easy negative）
- **按意图不相交切分**，从结构上排除跨集合泄漏：
  - 训练负样本意图：`takeaway, recommendation`（confusable，与 product-consult 最易混）+
    `calendar, play, email, iot, lists, alarm, music, audio`（remote）
  - 评测意图（训练里完全没出现过）：`qa, general, transport`（oos_confusable）+ `weather, news, social, cooking, datetime`（oos_remote）
- 产出：
  - `training/data/routing_train_v5.jsonl`：665 条 = 原 537 + 128 条负样本；`null` 从 7.1% → 25.0%，
    confusable : remote = 64 : 64，requesty : plain = 64 : 64
  - `training/data/external/m1n1_zh_neg_confusable.jsonl`（742）、`m1n1_zh_neg_remote.jsonl`（6960）：候选池
  - `eval/oos-set-v1.jsonl`（77 条，v2 格式）+ `eval/oos-set-v1.manifest.json`：OOS 评测切片
- [v5 校验记录](../eval/results/validate_v5_oos.json)：**0 errors, PASS**
  （8 条 warning 是原模板数据里同输入不同 `last_order_no` 的重复，非本次引入）
- `oos-set-v1` 有 76/77 是 `null`，所以这里扣掉的分基本是**误路由**；业务侧的漏检仍然看 `test-set-v3`
- 人工裁决后冻结：原始 80 条里删掉 3 条不可标注样本（`oosv1_0006 它必须被品尝`、`oosv1_0021 请调查此事`、
  `oosv1_0057 用微博发` —— 这三条没有先行词或句子被截断），把
  `oosv1_0027 计划将来公布什么样的特性` 从 `null` 改成 `product-consult`。裁决用 `--drop/--relabel` 写入并在
  `notes` 留 `adjudication=` 痕迹，再 `--freeze` 重算 sha256 与分布：
  现在 `rows=77`、`label_distribution={null: 76, product-consult: 1}`、`review_status=reviewed`、
  `sha256=2062062009b46f6afbd56749b725908064c532d979dee7a90b684a21c39ea74f`

```powershell
# 复现这次裁决（先重建确定性样本，再落地人工结论）
python training\make_m1n1_negatives.py
python training\make_m1n1_negatives.py --drop oosv1_0006,oosv1_0021,oosv1_0057 --relabel oosv1_0027=product-consult
python training\make_m1n1_negatives.py --freeze
```

训练（`routing_train.jsonl` 未覆盖，`LoRA-adapter-v4` 仍对应它）：

```powershell
python training\train_qlora.py `
  --model-dir G:\AI\models\Qwen3-1.7B-base `
  --train-file training\data\routing_train_v5.jsonl `
  --output-dir training\outputs\LoRA-adapter-v5 `
  --epochs 2 --max-length 512
```

167 个优化步、1330 个 micro-step、末步 loss 0.0163、峰值显存 **3.14 GiB**（与 v4 相同）。
适配器输出 `training/outputs/LoRA-adapter-v5/`（约 70 MB，未提交 Git）。

### v5 结果：必须同时看两个集合

| 路由 | `test-set-v3` 95 条（业务，测漏检） | `oos-set-v1` 77 条（异分布 OOS，测误路由） |
| --- | --- | --- |
| rules（关键词规则） | 53/95 = 55.8% | 74/77 = 96.1% |
| Qwen3-1.7B base | 65/95 = 68.4% | 73/77 = 94.8% |
| **LoRA-adapter-v4**（无外部负样本） | **89/95 = 93.7%** | 45/77 = **58.4%** |
| **LoRA-adapter-v5**（+128 条 M1N1 负样本） | 86/95 = 90.5% | **75/77 = 97.4%** |

`need_clarify` 准确率：v4 在两个集合上都是 95/95、77/77；v5 是 93/95、77/77；base 在 OOS 上只有 44/77 = 57.1%
（未微调的模型动不动就追问）。

配对 McNemar 精确检验（同一批样本，逐条对齐）：

| 对比 | 集合 | 正确数 | 不一致对 | p |
| --- | --- | --- | --- | --- |
| v4 vs v5 | test-set-v3 | 89 vs 86 | 8 / 5 | **0.58** |
| base vs v5 | test-set-v3 | 65 vs 86 | 2 / 23 | 1.9e-5 |
| rules vs v5 | test-set-v3 | 53 vs 86 | 4 / 37 | 1.0e-7 |
| v4 vs v5 | oos-set-v1 | 45 vs 75 | **0 / 30** | 1.9e-9 |
| base vs v5 | oos-set-v1 | 73 vs 75 | 2 / 4 | 0.69 |
| rules vs v5 | oos-set-v1 | 74 vs 75 | 2 / 3 | 1.0 |

在域外集上，v5 修正了 v4 的 30 个错误，没有新增错误。77 条用例的总体错误率从 32/77（41.6%）降至 2/77（2.6%）。单独统计应返回 `null` 的 76 条，技能误触发率从 32/76（42.1%）降至 2/76（2.6%）。规则与 v5 在域外集上仅差 1 条，现有结果无法证明 v5 在该集优于规则。

业务集上 v5 比 v4 少判对 3 条（p ≈ 0.58）。这组数据不足以判定差异，也不能据此认定两版等效。

### v5 的错例与 v6 设计动机

v4→v5 在 `test-set-v3` 上丢的 8 条里有 6 条是同一形态：荒诞但在问"你们自己的产品能不能做 X"，被吃成了 `null`
（`v3_w09 你们的产品能治感冒吗`、`v3_w08 你们这套系统能算命或者看风水吗`、`v3_w14 我要给玉皇大帝开一张发票`）。
一个可能的解释是模型更依赖话题，忽略了用户是否在问本公司的产品。v6 用成对样本检验这个猜想。

v5 残留的 2 条误路由是有价值的困难样本，故意保留：`oosv1_0015 请提醒我时间 → order-query`、
`oosv1_0051 我不满意淘宝请帮我 → human-handoff`（投诉句式但投诉对象是第三方，`null` 才是对的）。

## v6：所有格对比样本（结论：专项探针改善，保留 v5）

脚本 `training/make_v6_contrastive.py`（`--seed 626`）。两条设计规则写进了脚本 docstring：

1. **成对对比**。24 个荒诞谓词（"帮我遛狗""把感冒治好""算出我这个八字合不合"…）每个出现两次：
   带公司锚点（`你们的{系统}能{X}吗` / `贵公司的{系统}能不能{X}`…）标 `product-consult`，
   不带锚点（`有人能{X}吗` / `哪里能{X}` / `{X}该找谁做`…）标 `null`。两组的句式也有差别，
   这样模型没法靠"问题离谱 → 判个技能"取胜（那条会把 97.4% 的 OOS 打回去）。锚点里的系统名
   从 7 个词里随机取，谓词用词刻意避开 `test-set-v3` 的 w07/w08/w09/w12/w14 原句。
2. **按谓词整组留出**。`template_group` 就是谓词，所以一对永不分跨集合。16 个谓词进训练，
   8 个谓词完全不进训练，写进 `eval/possessive-probe-v1.jsonl`（16 条，8 null + 8 product-consult）。
   这个 probe 是全新的、从未参与训练的集合，**用于观察未见谓词上的表现**；
   `test-set-v3` 只能说明被针对的那一类动了（因为它那几条失败输入就是这一族的灵感来源）。

另外补 10 条 `坐席/授权席位` 的说法修 v5 唯一一条非-null 回退（`v3_p05` 被读成"人工坐席"→ human-handoff）。

产出：`training/data/routing_train_v6.jsonl` 707 条 = v5 的 665 + 42 新（32 条对比 + 10 条坐席），
`null` 25.0% → 25.7%，`product-consult` 98 → 124。
[v6 校验记录](../eval/results/validate_v6.json)：**0 errors, PASS**。

**frozen_guard（本次新增的永久防线）**：第一版脚本差点把 `test-set-v3:v3_p05` 的原句
"合同期内可以增加坐席数量吗" 一字不差写进训练集 —— v6 这一族本来就是照着 test-set-v3 的失败样例设计的，
抄测试集不是理论风险而是实际操作里真会发生的事。`validate_dataset.py` 报了 3 errors 之后，
`make_v6_contrastive.py` 里加了 `frozen_guard()`：任何新行与 `test-set-v3` / `oos-set-v1` / `routing_val`
的字符 bigram Jaccard ≥ 0.8 就直接拒绝写文件（复用 `agentapp.dataset_checks` 同一套度量）。
现在输出 `frozen_guard: 58 new rows vs 225 frozen rows -> clean`，句面已改写为"合同还没到期可以追加坐席吗"。

```powershell
python training\make_v6_contrastive.py
python training\train_qlora.py `
  --model-dir G:\AI\models\Qwen3-1.7B-base `
  --train-file training\data\routing_train_v6.jsonl `
  --output-dir training\outputs\LoRA-adapter-v6 `
  --epochs 2 --max-length 512
```

177 个优化步、1414 个 micro-step、1207.85 秒、峰值显存 **3.14 GiB**（与 v4/v5 相同）。
v6 同样是**从冻结的 base 全新训练**的适配器（不是接着 v5 续训），所以 v5→v6 仍是单变量对比。

### v6 结果：probe 显著变好，两个冻结集合点估计变差

`eval/mcnemar.py`（本次新增，从 `*.predictions.jsonl` 按 `id` 对齐做精确二项检验）：

| 集合 | v5 | v6 | 不一致对 | 精确 p | 读法 |
| --- | --- | --- | --- | --- | --- |
| `possessive-probe-v1` 16（未见谓词） | 8/16 = 50.0% | **15/16 = 93.8%** | 1 / 8 | **0.039** | 小样本上的探索性结果 |
| `test-set-v3` 95（漏检） | 86/95 = 90.5% | 79/95 = 83.2% | 13 / 6 | 0.167 | 点估计掉 7 点，**不到显著** |
| `oos-set-v1` 77（误路由） | 75/77 = 97.4% | 72/77 = 93.5% | 4 / 1 | 0.375 | 同样不显著 |

`need_clarify`：v6 在三个集合上 92/95、77/77、16/16；相对 v5 只有 1 条不一致（`v3_w06`），p=1。
probe 上 rules 12/16 = 75.0%、base 8/16 = 50.0%、v5 8/16 = 50.0%（v5 的 product 子项 **0/8**）。

v6 修好了预期的 6 条（w07/w08/w09/w12/w14/p05 全对），代价是 13 条新的失败，而且**方向高度一致**：

| 指标（`test-set-v3`） | v4 | v5 | v6 |
| --- | --- | --- | --- |
| product-consult 预测条数 | 28 | 21 | **33** |
| product-consult 精确率 | 0.964 | **1.000** | 0.788 |
| product-consult 召回率 | 1.000 | 0.778 | **0.963** |
| 预测为 `null` 的条数 | 9 | 17 | 9 |
| `weird_robustness` | 12/15 | 9/15 | 10/15 |

v6 在业务集上的产品咨询召回率从 0.778 升至 0.963，精确率从 1.000 降至 0.788。域外集上产品咨询的误报也从 0 条升至 3 条。v5、v6 都正确命中了唯一的产品咨询样本。

例如 `v3_h01 别转机器人了，给我接人工` 和 `v3_o17 订单 ZW20261215031 的产品名称是什么` 都被 v6 错分为产品咨询。新增样本中，公司称谓、产品名和提问句式经常一起变化，现有对照不足以区分各自的影响。

### 后续可验证的假设

可用独立业务数据检验模型是否过度依赖“你们的”等表述。

1. 补"含锚点但不是 product-consult"的对比：`你们这个订单 ZW… 发货了吗`→order-query、
   `你们的系统把我退款金额算错了`→after-sales、`你们客服电话多少我要转人工`→human-handoff。
2. 镜像那一半换成**对着助手本人**的能力问句（无公司/产品名词）：`你能帮我背一下将进酒吗`、
   `帮我把感冒治好好吗`→ null，覆盖 probe 修不到、test-set-v3 却在丢的那一类形态。
3. `oos-set-v1` 必须再验一次（v6 已经掉到 72/77，不能只优化业务侧）。

### 评测命令补充

```powershell
# v6 的对比样本是否只靠背题（关键判据，16 条未见谓词）
python eval\run_eval.py --results-dir .local-eval `
  --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base `
  --adapter-dir training\outputs\LoRA-adapter-v6 `
  --cases eval\possessive-probe-v1.jsonl --run-name qwen_lora_v6_probe_v1

# v5 vs v6 配对显著性
python eval\mcnemar.py `
  --a qwen_lora_v5_final_v3 --b qwen_lora_v6_final_v3 --show
```

## 评测

```powershell
# 旧 40 条测试集
python eval\run_eval.py --results-dir .local-eval `
  --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base `
  --adapter-dir training\outputs\LoRA-adapter-v4 --run-name qwen_lora_v4

# v2 开发草案（已用于错误分析，不再是最终 test）
python eval\run_eval.py --results-dir .local-eval `
  --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base `
  --adapter-dir training\outputs\LoRA-adapter-v4 `
  --cases eval\dev-set-v2.jsonl --run-name qwen_lora_v4_v2_draft

# 冻结的异分布 OOS 集合（误路由）
python eval\run_eval.py --results-dir .local-eval `
  --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base `
  --adapter-dir training\outputs\LoRA-adapter-v5 `
  --cases eval\oos-set-v1.jsonl --run-name qwen_lora_v5_oos_v1

# 冻结的业务测试集（漏检）
python eval\run_eval.py --results-dir .local-eval `
  --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base `
  --adapter-dir training\outputs\LoRA-adapter-v5 `
  --cases eval\test-set-v3.jsonl --run-name qwen_lora_v5_final_v3
```

注意：连续跑多个评测时 Windows 不会立刻释放上一进程的显存，第二组开始容易掉进 WDDM 内存溢出（表现为慢一个量级、
看起来像卡死）。分组单独跑，或每组之间确认 `nvidia-smi` 显存已回收。

历史结果与逐条预测可在 [评测目录](../eval/README.md) 中查看。

## 重要限制

1. 训练数据由模板合成，分布与测试集接近；100% 的评测结果说明流程和拟合能力，**不能证明泛化能力**。
   v5 只给 `null` 一类引入了来自公开数据集的异分布句子，四个业务技能的正样本仍然是模板合成，这条限制依然成立。
2. 旧版测试集只有 40 条，单人标注，统计上不稳定；`eval/dev-set-v2.jsonl` 有 50 条（已用于初步错误分析，作为 dev），`eval/test-set-v3.jsonl` 有 95 条已冻结的独立测试集（`review_status=reviewed`，含 15 条网上离谱客服提问改编的鲁棒性用例）；冻结前未用于训练。v5 起补充 `eval/oos-set-v1.jsonl`（77 条，异分布 OOS，人工裁决后冻结），v6 起补充 `eval/possessive-probe-v1.jsonl`（16 条，按谓词整组留出，**`review_status=pending` 尚未人工复核、未冻结**）。95 条单条样本占 1.05 个百分点，差异小于 ~5 个点时不要用点估计下结论；16 条的 probe 单条占 6.25 个点，结果仅供探索。
3. v4/v5/v6/base/rules 之间已做配对 McNemar 精确检验（`eval/mcnemar.py`，见「v5 结果」「v6 结果」小节），但**仍未做多随机种子重复训练**，也没有置信区间；v4 vs v5 在业务集合上 p=0.58、v5 vs v6 p=0.167 都只说明"当前数据量下无法区分"，不是"证明无差异"。v6 的 probe p=0.039 是在 16 条上做的、且这一族就是照着 test-set-v3 的失败形态设计的，多重比较下证据强度要打折。
4. 当前评测是单轮输入 + 可选 `last_order_no` 上下文，没有覆盖完整多轮对话、工具执行结果校验和客服回复质量。
5. 训练数据与旧测试集文本不重复，但都由类似模板构成；在对外汇报时应明确标注“template-based synthetic pilot”。
6. 数据切分检查：`eval/validate_dataset.py` 对 `routing_train.jsonl`、`routing_val.jsonl`、`eval/dev-set-v2.jsonl` 当前报告 0 errors；同一输入在不同上下文的重复仅作为 warning。
