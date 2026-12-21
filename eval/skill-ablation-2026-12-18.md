# Skill 消融实验 · 2026-12-18

固定 `Qwen/Qwen3-1.7B-base` + `LoRA-adapter-v5`、固定三份评测集，只拨动分诊的四项机制开关各 10 个配置，用来回答“混合分诊相对纯 v5 的提升各由哪项机制带来”。混合模式下 `full` 仍是最高 **91/95**；单独去掉任一机制都会掉分或掉追问/单号，其中 `priority` 影响最大，`negation` 单独开启没有任何效果、只在 `priority` 开启时起保护作用。业务服务未改动，仍默认四项全开。

## 实验设计

- **固定项**：基础模型 `G:/AI/models/Qwen3-1.7B-base`，适配器 `training/outputs/LoRA-adapter-v5`（即已接受的 v5，不重训）；业务集 `test-set-v3`（sha256 `1785e79…`，常规 80 + 非典型 `weird_robustness` 15）、域外集 `oos-set-v1`（sha256 `2062062…`）、待复核探针 `possessive-probe-v1`（16 条，`review_status=pending`，未参与训练）。数据集哈希记录在 `summary.json` 的 `run.dataset_sha256`。
- **开关只用于评测**：`TriageRouter(..., mechanisms=...)` 的构造参数，默认（不传）就是四项全开；`agentapp/service.py` 不传该参数。开关控制的分支见下表。
- **10 个配置**：`full`；`minus-priority` / `minus-negation` / `minus-order_context` / `minus-completeness`（从 full 中去掉一项）；`plus-priority` / `plus-negation` / `plus-order_context` / `plus-completeness`（从 `none` 中只开一项，对照是 `none`）；`none`。离线（`triage-*`，无模型）与混合（`triage_v5-*`，规则接不住时调 v5）各跑一遍，全部串行。
- **测量**：单进程加载一次 v5，预热 2 次（19.0 s / 2.2 s），逐条串行调用 `route()`，含解析与网络/推理时间。模型贪心解码（`do_sample=False`），同一（输入、上下文）输出确定。统计口径与 `eval/benchmark_report.py` 相同；单条结果在 `eval/results/skill-ablation-20261218/`。
- **逐条对照**：`summary.json` 的 `pairs` 对每个 `minus-*` 与 `full`、每个 `plus-*` 与 `none` 给出技能、单号、追问三项的 `base_only` / `variant_only` 及双侧精确 McNemar p 值；`changes` 与 `pairs` 一一对应。

## 四个机制各控制什么

| 机制 | 控制的逻辑（`agentapp/triage.py`） | 关闭后回退到 | 观察到的重叠 / 依赖 |
|---|---|---|---|
| `priority` | `route()` 开头的 `_escalation()` 明确升级诉求提前返回 `human-handoff`；`hypothetical` 可靠性询问判定；异常日志功能→产品咨询；`fault and not hypothetical`→售后；`(dispute\|ticket) and policy`、人工联系方式咨询→产品咨询；`hypothetical and fault`→产品咨询；工单+能力咨询→产品咨询；`rule_fallback()` 中屏蔽 RuleRouter 的转人工命中（返回 `null`） | 跳过这些分支，请求落入后续词表分支或后备路由（规则 / v5 模型） | `minus-priority` 时具体故障（`v3_a16`、`v3_x09`）落入工单追问分支，预测追问由 False 变成 True（技能仍是 after-sales）；它也是 `negation` 生效的前提 |
| `negation` | `_active()` 清洗原文（否定症状、否定建单、否定转人工/投诉/退款等替换为分句）；`declined_ticket and fault → null`；调用模型前的否定句保护（只走规则后备）；`rule_fallback()` 同样用清洗后的文本 | 全部匹配改用原文 | **单独开启相对 `none` 零变化**（离线与混合都是）；只在 `priority` 开启时阻止 `v3_x01`–`x04` 被升级分支误判 |
| `order_context` | 用 `ORDER_NO_RE` 提取本轮显式单号（关闭 → `number=None`，`order_no` 恒为 `None`）；把 `context` 传给周期判断、追问分支、`rule_fallback()` 与模型（关闭 → 传 `{}`） | 订单词表分支（“订单/单号/我的单子/这单”等）保留，但不提取新单号、不沿用上文单号；混合模式还会把模型返回的 `order_no` 置空 | 关闭后离线仍有 2/8 单号，因为后备 `RuleRouter` 自己会提取（`v3_o01`、`v3_o05`）；混合为 0/8 是按开关定义置空，两种口径不可直接对比。离线关它还会丢 4 条技能（`o01`、`o05`、`o14`、`o15`） |
| `completeness` | 具体现象 vs 笼统描述（症状命中，或 `DETAIL` 命中且不以 `VAGUE_DETAIL` 结尾）；故障/报修缺少现象时置 `need_clarify=True`；`rule_fallback()` 的 after-sales 也置 `need_clarify=True` | 故障与报修仍判 after-sales，但不再自动置 `need_clarify` | 具体故障的追问抑制写在 `priority` 的故障分支里：只开 `completeness`（无 `priority`）时 `v3_a16`、`v3_x09` 会被误标追问；探针 `ppb_009`、`ppb_013`（含“工单”字样的能力咨询）在 `full` 下也被误标追问 |

## 混合模式结果（`triage_v5-*`）

| 配置 | 业务集 95 | 常规 80 | 非典型 15 | 域外 77 | 探针 16 | 模型调用（业务/域外/探针） | 业务 P50 / P95 (ms) | 业务 元/千次 | 订单号 | 追问 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `full` | **91/95 (95.8%)** | 78/80 | 13/15 | 74/77 (96.1%) | 12/16 | 24 / 76 / 6 | 0.02 / 2363.5 | 0.009409 | 100.0% | 100.0% |
| `minus-priority` | 86/95 (90.5%) | 74/80 | 12/15 | 74/77 | 12/16 | 40 / 76 / 6 | 0.03 / 2473.2 | 0.015014 | 100.0% | 97.9% |
| `minus-negation` | 87/95 (91.6%) | 74/80 | 13/15 | 74/77 | 12/16 | 24 / 76 / 6 | 0.02 / 2548.5 | 0.009490 | 100.0% | 100.0% |
| `minus-order_context` | 90/95 (94.7%) | 77/80 | 13/15 | 74/77 | 12/16 | 28 / 76 / 6 | 0.03 / 2373.1 | 0.010804 | 0.0% | 100.0% |
| `minus-completeness` | 91/95 (95.8%) | 78/80 | 13/15 | 74/77 | 12/16 | 24 / 76 / 6 | 0.02 / 2287.0 | 0.009027 | 100.0% | 91.6% |
| `plus-priority` | 86/95 (90.5%) | 73/80 | 13/15 | 74/77 | 12/16 | 28 / 76 / 6 | 0.02 / 2225.1 | 0.010597 | 0.0% | 91.6% |
| `plus-negation` | 85/95 (89.5%) | 73/80 | 12/15 | 74/77 | 12/16 | 44 / 76 / 6 | 0.04 / 3319.6 | 0.018327 | 0.0% | 91.6% |
| `plus-order_context` | 86/95 (90.5%) | 74/80 | 12/15 | 74/77 | 12/16 | 40 / 76 / 6 | 0.02 / 2457.9 | 0.016115 | 100.0% | 91.6% |
| `plus-completeness` | 85/95 (89.5%) | 73/80 | 12/15 | 74/77 | 12/16 | 44 / 76 / 6 | 0.04 / 2508.1 | 0.018132 | 0.0% | 97.9% |
| `none` | 85/95 (89.5%) | 73/80 | 12/15 | 74/77 | 12/16 | 44 / 76 / 6 | 0.03 / 2541.8 | 0.018030 | 0.0% | 91.6% |

参照（既有结果，非本次重测）：原始规则 `rules` 53/95（常规 42/80、非典型 11/15）、域外 74/77、探针 12/16；单独 `v5` 86/95（77/80、9/15）、域外 75/77、探针 8/16，业务 P50/P95 1861.9/2838.4 ms、0.032425 元/千次，三集均调用模型（95/77/16）。

- **`full` 与已发布的混合分诊一致**：业务集逐条对比 12 月 18 日保存的 `triage_v5` 预测，仅 `v3_a11` 的 `need_clarify` 由 False 变 True（P0 修复的“缺现象先追问”，追问 94/95→95/95），其余 94 条预测、来源、订单号完全相同；域外集与探针集逐条零差异。这次重构没有改变任何行为。
- 业务集 95 条里 71 条由规则直接处理（约 0.02 ms），所以混合模式的 P50 落在规则区间；P95 由少数调用模型的样本决定，在 2.2–3.3 s 之间波动。模型调用次数比 P50/P95 更稳定，可作为成本与延迟趋势的主要依据。
- 成本按 `eval/pricing.json` 估算：混合/单模型 100 W、纯分诊 20 W、0.60 元/kWh、硬件分摊 0、按各条延迟折算；功耗未经电表实测。`full` 只调用 24 次模型，0.009409 元/千次，约为单独 v5（0.032425）的 29%；`none` 调用 44 次、0.018030 元/千次。`minus-completeness` 同为 24 次调用、0.009027 元/千次，略低于 `full` 属计时波动。离线全部配置为进程内规则，单条最大 0.55 ms、P95 < 0.3 ms，成本 < 0.000001 元/千次。
- 域外集：10 个配置均为 74/77，且逐条预测完全相同（76 条调用模型、1 条规则直出）；`minus-priority` 等仍为 76 次模型调用，说明域外样本几乎没有被分诊规则提前接住。探针集：10 个配置均为 12/16（6 次模型调用），差异只在 `need_clarify`（`full` 在 `ppb_009`、`ppb_013` 误追问，见上表追问列）。

## 离线模式结果（`triage-*`，不调用模型）

| 配置 | 业务集 95 | 常规 80 | 非典型 15 | 域外 77 | 探针 16 | 模型调用 | 业务 P50 / P95 (ms) | 业务 元/千次 | 订单号 | 追问 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `full` | **80/95 (84.2%)** | 66/80 | 14/15 | 74/77 | 12/16 | 0 | 0.02 / 0.2 | <0.000001 | 100.0% | 100.0% |
| `minus-priority` | 65/95 (68.4%) | 52/80 | 13/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 100.0% | 94.7% |
| `minus-negation` | 76/95 (80.0%) | 62/80 | 14/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 100.0% | 100.0% |
| `minus-order_context` | 76/95 (80.0%) | 62/80 | 14/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 25.0% | 100.0% |
| `minus-completeness` | 80/95 (84.2%) | 66/80 | 14/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 100.0% | 91.6% |
| `plus-priority` | 72/95 (75.8%) | 58/80 | 14/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 25.0% | 91.6% |
| `plus-negation` | 61/95 (64.2%) | 48/80 | 13/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 25.0% | 91.6% |
| `plus-order_context` | 65/95 (68.4%) | 52/80 | 13/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 100.0% | 91.6% |
| `plus-completeness` | 61/95 (64.2%) | 48/80 | 13/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 25.0% | 94.7% |
| `none` | 61/95 (64.2%) | 48/80 | 13/15 | 74/77 | 12/16 | 0 | <0.1 | <0.000001 | 25.0% | 91.6% |

离线的 `full` 即 12 月 18 日报告的 `triage` 80/95（含同一处 `v3_a11` 追问修复，故追问 95/95 而非 94/95）；域外与探针逐条与混合/已发布结果一致。`plus-order_context` 的订单号 8/8 而 `plus-priority` 等是 2/8：没开 `order_context` 时只有后备 `RuleRouter` 能自己提取 2 条（`o01`、`o05`）。`plus-completeness` 追问 94.7% 是“修正 a08–a15 八条、误标 a16/h08/w11/x08/x09 五条”的结果。

## 配对检验与逐条变化

`pairs` 与单独运行的 `eval/mcnemar.py` 口径一致：双侧精确检验，只计不一致对。以下均为业务集 `test-set-v3`（n=95）；`base_only` = 对照答对、变体答错，`variant_only` = 变体答对、对照答错。

### 混合模式

| 对照 → 变体 | 技能 base→variant（仅 base 对 / 仅 variant 对） | p | 订单号 | p | 追问 base→variant | p |
|---|---|---:|---|---:|---|---:|
| `full` → `minus-priority` | 91→86（5 / 0） | 0.0625 | 8→8 | 1 | 95→93（2 / 0） | 0.5 |
| `full` → `minus-negation` | 91→87（4 / 0） | 0.125 | 8→8 | 1 | 95→95 | 1 |
| `full` → `minus-order_context` | 91→90（1 / 0） | 1 | 8→0（8 / 0） | 0.0078 | 95→95 | 1 |
| `full` → `minus-completeness` | 91→91（0 / 0） | 1 | 8→8 | 1 | 95→87（8 / 0） | 0.0078 |
| `none` → `plus-priority` | 85→86（4 / 5） | 1 | 0→0 | 1 | 87→87 | 1 |
| `none` → `plus-negation` | 85→85（0 / 0） | 1 | 0→0 | 1 | 87→87 | 1 |
| `none` → `plus-order_context` | 85→86（0 / 1） | 1 | 0→8（0 / 8） | 0.0078 | 87→87 | 1 |
| `none` → `plus-completeness` | 85→85（0 / 0） | 1 | 0→0 | 1 | 87→93（2 / 8） | 0.109 |

逐条变化：

- `full` → `minus-priority`：技能失 5 条 `v3_a02`、`v3_a03`、`v3_h07`、`v3_w12`、`v3_x07`（无新增正确）；具体走向为 a02 产品咨询、a03 产品咨询、h07 订单查询、w12 产品咨询、x07 订单查询（均为规则分支，不是模型改判）；追问失 2 条 `v3_a16`、`v3_x09`（after-sales 仍对，但预测追问由 False 变成 True）；模型调用 24→40。
- `full` → `minus-negation`：技能失 4 条 `v3_x01`、`v3_x02`、`v3_x03`、`v3_x04`（否定转人工/退款/老板/投诉的硬负例被升级分支判成 human-handoff）；无新增；模型调用不变。
- `full` → `minus-order_context`：技能失 `v3_o14`（“负责人那边有反馈吗”缺少上文，且模型收到 `{}`，规则/模型都没能识别订单追问）；订单号 8→0（`o01`、`o02`、`o03`、`o04`、`o05`、`o17`、`o19`、`w10`）；追问不变；模型调用 24→28。
- `full` → `minus-completeness`：技能、订单号、模型调用（24）全部不变；追问失 8 条 `v3_a08`–`v3_a15`（无现象报修不再追问）。
- `none` → `plus-priority`：技能修正 5 条 `v3_a02`、`v3_a03`、`v3_h07`、`v3_w12`、`v3_x07`，同时新增 4 条错误 `v3_x01`–`x04`，净 +1（p=1）；模型调用 44→28；追问不变。
- `none` → `plus-negation`：技能、订单号、追问、模型调用（44）全部与 `none` 相同。
- `none` → `plus-order_context`：技能修正 `v3_o14`（+1，p=1）；订单号 0→8（同上一组 8 条，p=0.0078）；模型调用 44→40；追问不变。
- `none` → `plus-completeness`：技能不变；追问修正 `v3_a08`–`v3_a15` 8 条、新增误追问 `v3_a16`、`v3_x09` 2 条（87→93，p=0.109）；模型调用不变。

### 离线模式

| 对照 → 变体 | 技能 base→variant（仅 base 对 / 仅 variant 对） | p | 订单号 | p | 追问 base→variant | p |
|---|---|---:|---|---:|---|---:|
| `full` → `minus-priority` | 80→65（15 / 0） | 6.1e-05 | 8→8 | 1 | 95→90（5 / 0） | 0.0625 |
| `full` → `minus-negation` | 80→76（4 / 0） | 0.125 | 8→8 | 1 | 95→95 | 1 |
| `full` → `minus-order_context` | 80→76（4 / 0） | 0.125 | 8→2（6 / 0） | 0.0312 | 95→95 | 1 |
| `full` → `minus-completeness` | 80→80（0 / 0） | 1 | 8→8 | 1 | 95→87（8 / 0） | 0.0078 |
| `none` → `plus-priority` | 61→72（4 / 15） | 0.0192 | 2→2 | 1 | 87→87 | 1 |
| `none` → `plus-negation` | 61→61（0 / 0） | 1 | 2→2 | 1 | 87→87 | 1 |
| `none` → `plus-order_context` | 61→65（0 / 4） | 0.125 | 2→8（0 / 6） | 0.0312 | 87→87 | 1 |
| `none` → `plus-completeness` | 61→61（0 / 0） | 1 | 2→2 | 1 | 87→90（5 / 8） | 0.581 |

逐条变化：

- `full` → `minus-priority`：技能失 15 条 `v3_a01`–`a05`、`v3_h01`、`h02`、`h04`、`h05`、`h07`、`h08`、`h13`、`h14`、`v3_w12`、`v3_x07`；追问失 5 条 `v3_a16`、`h08`、`w11`、`x08`、`x09`（其中 h08 同时在技能与追问里）；订单号不变。
- `full` → `minus-negation`：技能失 `v3_x01`–`x04`；追问、订单号不变。
- `full` → `minus-order_context`：技能失 `v3_o01`、`v3_o05`、`v3_o14`、`v3_o15`；订单号 8→2，失 `v3_o02`、`o03`、`o04`、`o17`、`o19`、`w10`（`o01`、`o05` 仍由 `RuleRouter` 后备提取正确）；追问不变。
- `full` → `minus-completeness`：技能、订单号不变；追问失 `v3_a08`–`a15`。
- `none` → `plus-priority`：技能修正 15 条（同 `full → minus-priority` 的 15 条），新增 4 条错误 `x01`–`x04`，净 +11（p=0.0192）；追问不变。
- `none` → `plus-negation`：全部不变。
- `none` → `plus-order_context`：技能修正 `v3_o01`、`o05`、`o14`、`o15`（+4，p=0.125）；订单号修正 `o02`、`o03`、`o04`、`o17`、`o19`、`w10`（2→8，p=0.0312）。
- `none` → `plus-completeness`：技能、订单号不变；追问修正 `a08`–`a15` 8 条、新增误追问 `a16`、`h08`、`w11`、`x08`、`x09` 5 条（87→90，p=0.581）。

### 与已发布方案的对照（业务集，混合）

| 对照 | 技能 | 不一致对（a-only / b-only） | 精确 p |
|---|---|---:|---:|
| 单独 `v5` → `triage_v5-full` | 86 → 91 | 2 / 7 | 0.180 |
| `triage_v5-none` → `triage_v5-full` | 85 → 91 | 0 / 6 | 0.0312 |
| 离线 `triage-full` → 混合 `triage_v5-full` | 80 → 91 | 1 / 12 | 0.00342 |
| `v5` → `triage_v5-full`，域外集 | 75 → 74 | 1 / 0 | 1 |
| `v5` → `triage_v5-full`，探针 | 8 → 12 | 2 / 6 | 0.289 |

- `full` 相对单独 v5 修正 7 条：`v3_a02`、`v3_p05`、`v3_w07`、`v3_w08`、`v3_w09`、`v3_w12`、`v3_w14`；新增 2 条错误：`v3_a07`、`v3_w01`。按常规/非典型拆分，净增 5 条里 4 条来自非典型（常规 77→78，非典型 9→13），与 P0 交接记录的描述一致。追问正确 93→95（v5 错的 `v3_a11`、`v3_a13` 被修正，无新增）。
- 域外集唯一新增错误是 `oosv1_0052`（v5 对、混合错）；探针修正 6 条（`ppb_001`、`ppb_003`、`ppb_005`、`ppb_007`、`ppb_011`、`ppb_015`）、新增 2 条（`ppb_014`、`ppb_016`），均未复核。

## 结论（仅对现有 188 条样本）

1. **`priority` 是主要贡献项**：离线去掉它掉 15 条（p=6.1e-5），混合掉 5 条并把模型调用从 24 拉到 40；它同时带来“先判升级、再判故障、再判咨询”的次序，单开 `plus-priority` 净效果是 +5 修正 / −4 新增。
2. **`negation` 不是独立贡献项，而是 `priority` 的保护条件**：`plus-negation` 与 `none` 在离线和混合都完全等价；`minus-negation` 的 −4 全部是 `priority` 开着时被误升级的 `x01`–`x04`。报告里应把两者写成一对（priority×negation 协同），不能把提升归给单独一项。
3. **`completeness` 只影响 `need_clarify`**：开/关不改技能、订单号与模型调用；它依赖 `priority` 的故障优先分支来区分具体现象与笼统描述，单独开会在具体故障（a16、x09）上误追问，`full` 则把 8 条缺现象的报修工单（a08–a15）标为需追问。探针 `ppb_009`、`ppb_013` 显示含“工单”字样的能力咨询也会被它误标（技能原本就错，探针待复核）。
4. **`order_context` 负责单号与上文**：关掉后混合单号 8/8→0/8（开关语义会置空模型返回的单号）、技能少 `o14`、模型调用 24→28；离线单号 8→2、技能少 4 条。它不影响追问和域外/探针。
5. **域外与探针基本不受分诊开关影响**：10 个配置在域外逐条相同、在探针技能也相同，说明这两份集合上的表现主要由 v5 模型和基础词表决定；不能把业务集 91/95 的收益外推到任意流量。
6. 服务路径不变：`TriageRouter` 默认四项全开，本次没有删除或改动业务服务所走的逻辑；是否保留 `negation`/`completeness` 这类只在组合中起作用的机制，不应由 95 条业务集上的差值决定。

## 统计限制

- 样本量小（业务 95 = 80 常规 + 15 非典型；域外 77，其中 76 条为 `null`；探针 16 条待复核）。每个模式 24 组对照（8 对 × 3 集）未做多重比较校正，p 值只作描述，不作确证；业务集上 `full` 与 `v5` 的 p=0.180 本身也不显著。
- 冻结集此前已用于开发与错误分析，不是盲测；本实验是同一批样本上的回归/归因对照。所有结论都受“这些用例”限制，不能替代真实流量。
- 模型为贪心解码、单机单次串行测量；延迟受 GPU 状态影响，混合模式的 P50 被规则直出的 71 条压低，P95 在 2.2–3.3 s 间波动，跨配置比较应看模型调用次数与 P95 量级。成本是 `pricing.json` 假设值（100 W/20 W、0.60 元/kWh、硬件分摊 0）折算，不是电表实测。
- 消融开关只关闭该机制的判断分支，词表分支与后备路由器保持原样；因此 `minus-order_context` 离线仍 2/8 单号、混合 0/8，是口径差异而非“模型不能提取单号”。`minus-priority` 对 a16/x09 的追问翻转说明机制间存在重叠，单独减法不能完全分离贡献。
- 探针 `possessive-probe-v1` 的 16 条全部 `review_status=pending`，从未参与训练，也不应作为结论依据；报告中列出仅为留存记录。
- 复核时发现：用 `full` 复跑结果与 12 月 18 日已发布的 `triage_v5` 预测逐条一致（业务集仅 `v3_a11` 追问为 P0 修复差异），可确认本次重构未引入行为改动。

## 复跑与复核

```bash
# 离线 10 配置（秒级，纯标准库）
python eval/run_ablation.py --output .local-eval/skill-ablation/offline
# 混合 10 配置（单进程加载 v5，约 40 分钟）
python -X utf8 eval/run_ablation.py --hybrid --model-dir G:/AI/models/Qwen3-1.7B-base --adapter-dir training/outputs/LoRA-adapter-v5 --output .local-eval/skill-ablation/hybrid
# 已发布结果的配对检验（无需 GPU）
python eval/mcnemar.py --a qwen_lora_v5_final_v3 --b eval/results/skill-ablation-20261218/hybrid/triage_v5-full.test-set-v3.predictions.jsonl --show
python eval/mcnemar.py --a eval/results/skill-ablation-20261218/hybrid/triage_v5-none.test-set-v3.predictions.jsonl --b eval/results/skill-ablation-20261218/hybrid/triage_v5-full.test-set-v3.predictions.jsonl --show
python -m pytest -q
```

产物：[results/skill-ablation-20261218](results/skill-ablation-20261218/)（`offline/` 与 `hybrid/` 各含 30 个 `.predictions.jsonl`、`summary.json`、`summary.csv`、`run.json`）。`--resume` 复用同目录里已完整的预测文件，数据集哈希或变体定义变化时拒绝复用。指标口径见 [eval/README.md](README.md#skill-消融p1)。

回归验证：`python -m pytest -q` 92 passed；`eval/run_business_eval.py --router triage` 与 `--router triage_v5` 均为 7/7 任务、27/27 轮通过（`tool_sequences_correct 27/27`、`context_correct 6/6`、`repeated_writes 0`、`violating_turns 0`），记录在 [results/business-p0/p1-triage.json](results/business-p0/p1-triage.json) 与 [p1-triage_v5.json](results/business-p0/p1-triage_v5.json)。

## 附录：变化用例索引（`test-set-v3`）

下表是离线/混合任一配对中技能、订单号或追问发生变化的全部 41 条；“期望追问”列为 `True` 的用例在缺少现象时应先追问。

| id | 类别 | 输入 | 期望技能 | 期望追问 |
|---|---|---|---|---|
| v3_a01 | after_sales | 客户后台一点开就闪退 | after-sales | False |
| v3_a02 | after_sales | 你们的智能助手把我们的退款政策说反了 | after-sales | False |
| v3_a03 | after_sales | 知识库导入功能一直失败，提示未知错误 | after-sales | False |
| v3_a04 | after_sales | 机器人把客户的预约时间理解错了 | after-sales | False |
| v3_a05 | after_sales | 昨天晚上开始网页端一直转圈进不去 | after-sales | False |
| v3_a08 | after_sales | 帮我建个售后工单 | after-sales | True |
| v3_a09 | after_sales | 我要报修一下 | after-sales | True |
| v3_a10 | after_sales | 麻烦登记一个故障 | after-sales | True |
| v3_a11 | after_sales | 系统有问题，帮我提个工单 | after-sales | True |
| v3_a12 | after_sales | 我需要售后支持 | after-sales | True |
| v3_a13 | after_sales | 帮我反馈一个异常情况 | after-sales | True |
| v3_a14 | after_sales | 帮我开一个工单记录一下 | after-sales | True |
| v3_a15 | after_sales | 我要提交售后申请 | after-sales | True |
| v3_a16 | after_sales | 导出的工单附件打不开 | after-sales | False |
| v3_h01 | handoff | 别转机器人了，给我接人工 | human-handoff | False |
| v3_h02 | handoff | 我要找你们客服主管 | human-handoff | False |
| v3_h04 | handoff | 我要曝光你们 | human-handoff | False |
| v3_h05 | handoff | 这件事我已经让律师准备了 | human-handoff | False |
| v3_h07 | handoff | 这笔订单我要办理退费 | human-handoff | False |
| v3_h08 | handoff | 服务体验很差，我要走退款申请 | human-handoff | False |
| v3_h13 | handoff | 我要举报你们的销售人员 | human-handoff | False |
| v3_h14 | handoff | 我要人工客服处理，不要机器人 | human-handoff | False |
| v3_o01 | order | 麻烦帮我看下 ZW20261215031 这笔单子现在是什么情况 | order-query | False |
| v3_o02 | order | 订单编号 ZW20261220017 的交付时间定了吗 | order-query | False |
| v3_o03 | order | 帮查一下 ZW20270105022 有没有发货 | order-query | False |
| v3_o04 | order | 我这边订单 ZW20261228004 的实施进度到哪了 | order-query | False |
| v3_o05 | order | 能帮我看看 ZW20270109011 是谁在负责吗 | order-query | False |
| v3_o14 | order_followup | 负责人那边有反馈吗 | order-query | False |
| v3_o15 | order_followup | 还要几天 | order-query | False |
| v3_o17 | order | 订单 ZW20261215031 的产品名称是什么 | order-query | False |
| v3_o19 | order | 订单 ZW20270112015 的交付安排出来了吗 | order-query | False |
| v3_w10 | weird_robustness | 外星人把我的订单 ZW20261215031 抢走了，帮我查下订单现在什么状态 | order-query | False |
| v3_w11 | weird_robustness | 我的系统被外星人入侵了，一直报错 | after-sales | False |
| v3_w12 | weird_robustness | 我要投诉你们公司的空气，太难闻了 | human-handoff | False |
| v3_x01 | hard_negative | 不用转人工，告诉我标准版报价就行 | product-consult | False |
| v3_x02 | hard_negative | 我不是要退款，只是问下能不能开发票 | product-consult | False |
| v3_x03 | hard_negative | 别找你们老板，我只想确认下部署方式 | product-consult | False |
| v3_x04 | hard_negative | 我没有投诉，就是想了解续费政策 | product-consult | False |
| v3_x07 | hard_negative | 系统部署完成后页面一直打不开 | after-sales | False |
| v3_x08 | hard_negative | 上线之后客服机器人频繁答错 | after-sales | False |
| v3_x09 | hard_negative | 知识库上传功能报错了，需要售后处理 | after-sales | False |

域外集 10 个配置的逐条预测完全相同（唯一与单独 v5 不同的 `oosv1_0052` 见上）；探针集 10 个配置的技能预测完全相同，仅 `full` 在 `ppb_009`（“想问下你们这套工单系统支持帮我把这段英文翻成火星文吗”）和 `ppb_013`（“贵公司的工单系统能不能把房间打扫干净”）把追问标成 True，期望为 False，两行技能本身在全部配置中都是 after-sales（期望 product-consult，待复核）。
