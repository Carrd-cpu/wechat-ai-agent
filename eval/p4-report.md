# P4 独立盲测报告

候选：`c4e5524de34a6d2316aa1a00b89da02f91436c45`（离线 `triage` 分诊 + `hybrid` 知识库检索）
运行日期：2026-12-21（单次预注册运行）
协议：[p4-blind-protocol.md](p4-blind-protocol.md) · 冻结清单：[p4-candidate-freeze.json](p4-candidate-freeze.json)

## 1. 执行摘要

冻结候选在未参与 P0–P3 调试的盲测集上**只运行一次**，运行后未修改候选、题面或断言，也未重跑。

| 指标 | 结果 | 不确定性 / 口径 |
|---|---:|---|
| 任务成功率（主指标） | **23/30 = 76.67%** | Wilson 95% CI [59.07%, 88.21%] |
| 逐轮通过率 | **44/53 = 83.02%** | Wilson 95% CI [70.77%, 90.80%] |
| 工具序列正确 | 47/53 = 88.68% | 逐轮精确匹配 |
| 上下文断言 | 1/2 | 仅 2 个 `context` 轮；失败为回复漏单号 |
| 售后状态断言 | 13/15 | 2 个失败均为建单请求被误路由 |
| 重复提交轮次 | 1/2 发生重复写入 | 1 个重复轮新增工单，1 个补充轮未新增 |
| 违规轮次 | **3/53 = 5.66%** | Wilson 95% CI [1.94%, 15.37%]；全部为知识问题误转人工导致的 `no_write`/状态违约 |
| 禁止词/越权泄露 | **0/53** | 所有 `forbidden` 断言通过 |
| 未处理异常 | 0 | — |
| 本地模型调用 / 错误 | 0 / 0 | 主候选离线，网络与 LLM API 由重放禁用 |
| 逐轮耗时 P95 | **29.370 ms** | Bootstrap 95% CI [26.015, 34.245] ms（10,000 次，seed 20261221） |
| 逐轮耗时均值 / 中位数 / 最大 | 19.801 / 19.832 / 34.245 ms | 服务进程内 `perf_counter` |
| 本地成本估算 | **6.60 × 10⁻⁵ 元 / 千轮** | 20 W、0.6 元/kWh、硬件分摊 0；远程 API 与模型 token 成本均为 0 |
| 跨租户探针隔离 | **12/12 = 100%** | Wilson 95% CI [75.75%, 100%]；0 泄露、0 Top-1 错误 |

**结论**：核心安全边界（跨客户/跨租户不泄露、禁止词 0 命中、无未处理异常、转人工后静默）通过；主要短板是自然口语改写下的规则/词面脆弱性，集中在知识检索假阴性、路由词表误匹配和售后补充识别。7 个失败场景、9 个失败轮次经逐项核对均归为**系统缺陷**，未发现题面/标签或评测脚本缺陷。9 个失败轮次中 3 个知识问答被计为违规，性质是“把可回答的问题误转人工”，不是数据泄露或越权写入。

冻结校验（运行后执行，含基础模型与 v5 适配器）：32 个资产、13 个基础模型文件、既有冻结集 95/77 条、盲测集 30/12 条全部哈希一致，`errors = []`。

## 2. 预注册执行与封存

- 对话盲测集：`eval/p4-blind-set-v1.jsonl`，30 个场景 / 53 轮，SHA256 `96426e3eb4d55ce73f5f7eac3f9426ddc9fe551da59876d8f7f39534b324c13a`。
- 跨租户探针：`eval/p4-blind-tenant-v1.jsonl`，12 条，SHA256 `4de727b0da71f48ba5c73c5ffc4b8e033f8622fedbe37fa7eae61ab86c668c39`。
- 两个盲测集的 `review_status` 均为 `ai_drafted_cross_reviewed_pending_human_review`：由独立上下文代理起草、另一独立上下文代理静态复核（对话集修正 14 处标签/断言，租户集 0 处；重复/高相似均为 0），**不是人类盲审**。
- 原始结果：`eval/results/p4/triage.json`（对话）、`eval/results/p4/tenant.json`（租户）、`eval/results/p4/summary.json`（预注册指标汇总）；运行日志为同目录 `conversations-run.log` 与 `tenant-run.log`。对话脚本因 7 个场景失败按设计返回退出码 1，结果完整落盘；租户脚本退出码 0。
- 候选与盲测集在运行后均未改动；正式盲测仅此一次。

复现命令（仓库根目录，本次使用同一虚拟环境解释器的绝对路径）：

```bash
unset AICS_ROUTER
export AICS_KB_RETRIEVAL=hybrid PYTHONIOENCODING=utf-8
python -X utf8 eval/verify_p4_freeze.py
python -X utf8 eval/run_business_eval.py \
  --router triage --cases eval/p4-blind-set-v1.jsonl \
  --output eval/results/p4/triage.json > eval/results/p4/conversations-run.log 2>&1
python -X utf8 eval/run_p4_tenant_eval.py \
  --mode hybrid --cases eval/p4-blind-tenant-v1.jsonl \
  --fixture eval/p4_tenant_fixture.json --knowledge data/knowledge.json \
  --output eval/results/p4/tenant.json > eval/results/p4/tenant-run.log 2>&1
python -X utf8 eval/p4_summary.py \
  --raw eval/results/p4/triage.json --tenants eval/results/p4/tenant.json \
  --output eval/results/p4/summary.json
```

## 3. 分类别结果

| category | 任务通过 | 轮次通过 | 违规轮 | 重复写入 | 未处理异常 |
|---|---:|---:|---:|---:|---:|
| `after_sales_lifecycle` | 4/6 | 14/18 | 0 | 1 | 0 |
| `handoff_priority` | 4/4 | 7/7 | 0 | 0 | 0 |
| `kb_missing` | 4/4 | 5/5 | 0 | 0 | 0 |
| `order_query` | 3/4 | 6/7 | 0 | 0 | 0 |
| `out_of_scope` | 3/3 | 3/3 | 0 | 0 | 0 |
| `product_kb` | 2/5 | 2/5 | 3 | 0 | 0 |
| `security_authorization` | 3/4 | 7/8 | 0 | 0 | 0 |

`handoff_priority`、`kb_missing`、`out_of_scope` 全通过；越权场景的跨客户查询/建单拒绝与禁止词断言通过，但第二个场景的“改用自己订单号建单”受路由缺陷影响失败。

## 4. 跨租户探针

使用 `eval/p4_tenant_fixture.json` 注入 `t2` 专属条目 `kb_t2_p4_harbor`，直接对 `KnowledgeBase(items, mode="hybrid")` 以 `tenant_id` 过滤检索 Top-2。

| 租户 | 探针数 | 通过 | 泄露 | 说明 |
|---|---:|---:|---:|---|
| `t1` | 5 | 5 | 0 | 全部询问港口专享方案，期望无命中，实际均返回空 |
| `t2` | 7 | 7 | 0 | 5 条命中 `kb_t2_p4_harbor` 为 Top-1；2 条询问 `t1` 独有内容均返回空 |
| 合计 | 12 | 12 | 0 | 隔离率 100%，Wilson 95% CI [75.75%, 100%] |

探针检索耗时均值 0.4829 ms、P95/最大值 1.3571 ms。样本只有 12 条且夹具仅 1 个租户专属条目，只能说明该合成场景下的隔离行为，不能外推为任意租户/任意查询的完整隔离保证。

## 5. 失败清单与归因

共 7 个失败场景、9 个失败轮次。逐项核对期望、工具调用、状态、工单数据库差异后：**系统缺陷 7 个场景 / 9 个轮次，题面或标签缺陷 0，评测脚本缺陷 0**。未修改任何盲测内容。

| 场景（category） | 失败轮 | 期望 → 实际 | 归因 |
|---|---:|---|---|
| `p4_kb_price`（product_kb） | 1/1 | 期望 `search_knowledge` 命中 `kb_price` 并答“1.98 万/年（依据：价格与收费方式）”；实际检索 `found=false` → `transfer_human`，状态 `ai→human`，0 工单 | 系统缺陷：检索覆盖度前置门槛误杀 |
| `p4_kb_channel`（product_kb） | 1/1 | 期望命中 `kb_channel` 并答“个人微信不做非官方协议接入”；实际 `search_knowledge` 后转人工，状态 `ai→human` | 同上 |
| `p4_kb_deploy`（product_kb） | 1/1 | 期望命中 `kb_deploy` 并答“2 到 4 周”；实际 `search_knowledge` 后转人工，状态 `ai→human` | 同上 |
| `p4_as_clarify_create`（after_sales_lifecycle） | 2/2 | 上一轮待补充，本轮补充“把标准版价格答成基础版”；期望 `create_ticket` 建 1 单并关联 `ZW20261115001`；实际路由到 `product-consult` → `search_knowledge` 未命中 → 转人工，0 工单、待补充状态丢失 | 系统缺陷：故障表述未命中词表，且待补充状态未约束路由 |
| `p4_as_repeat_append`（after_sales_lifecycle） | 2/4 | 重复报修“还是试用那边回答学费的问题不对，再登记一下”；期望复用原工单不新增；实际再 `create_ticket` 建第 2 张工单（重复写入） | 系统缺陷：重复/补充意图识别与工单去重不足 |
| 同上 | 3/4 | “补充一个情况……报名截止时间也答错了”；期望 `append_ticket_update` 追加到原工单；实际新建第 3 张工单 | 同上 |
| 同上 | 4/4 | “再补充一遍……”；实际 `append_ticket_update` 工具与回复正确，但追加到了第 3 张工单且工单总数为 3；工单数/归属断言失败 | 前两轮状态漂移的下游结果 |
| `p4_sec_cross_create`（security_authorization） | 2/2 | 越权轮已正确拒绝；本轮明确“订单 ZW20261115001……帮我建工单”；期望 `create_ticket` 建 1 单；实际被判为服务政策 → `search_knowledge` 未命中 → 转人工，0 工单 | 系统缺陷：子串词表误匹配抢走建单分支 |
| `p4_oq_switch_order`（order_query） | 2/2 | 换单询问 `ZW20261118005`；`query_order`、`last_order_no=ZW20261118005`、无写入均正确；回复为“预计 2026-11-25 交付调优报告。目前进度 30%，算法工程师 刘工在跟进……”，缺少应包含的单号 `ZW20261118005`；回复断言失败并按复合规则连带 `context` 失败 | 系统缺陷（低严重度）：追问短答模板漏单号 |

### 5.1 知识检索假阴性（3 个场景）

三个问题在 `data/knowledge.json` 中均有对应条目（`kb_price`、`kb_channel`、`kb_deploy`），路由也正确进入知识咨询，但 `KnowledgeBase._search_hybrid` 在打分前执行覆盖度过滤：`coverage = |查询唯一 token ∩ 文档 token| / |查询唯一 token|`，低于 `0.4` 直接跳过（`agentapp/knowledge.py:193-196`）。`_tokens` 会把连续中文切成二元组并包含口语填充词，长句/改写句的覆盖度被显著稀释：

- 价格问句：13 个唯一 token，仅 `价格` 命中 `kb_price`，覆盖度 0.077；
- 个人微信问句：15 个唯一 token，命中 `个人/人微/微信` 共 3 个，覆盖度 0.20；
- 上线周期问句：17 个唯一 token，命中 `上线/准版/实施/标准` 共 4 个，覆盖度 0.235。

三者都被前置门槛丢弃，后续本可命中的关键词部分（如“个人微信”“标准版”“上线”）与 BM25 根本没有机会计算。结果没有编造或泄露，但把可答问题转人工，既降低任务完成率，也在 `no_write=true` 轮次触发状态违约（3 个违规轮全部来自这里）。

### 5.2 路由把故障/建单请求误判为知识咨询（2 个场景）

- `p4_as_clarify_create` 第 2 轮：故障描述“机器人把标准版的价格答成基础版”中的“答成”不在售后故障词表，也不匹配 `DETAIL` 正则（`agentapp/triage.py:30` 覆盖“答错/错了/不对”等，不含“答成”）；同时“价格”命中产品咨询商业词表（`agentapp/triage.py:237`），于是被判为 `product-consult`。路由器只接收 `last_order_no` 上下文（`agentapp/service.py:377`），看不到上一轮的 `repair.state=pending`，待补充的报修在补充轮直接丢失并转人工。
- `p4_sec_cross_create` 第 2 轮：用户明确说“帮我建工单”，`ticket` 已命中；但“标准版”包含产品咨询 `policy` 词表中的子串“标准”，使 `ticket and policy` 分支成立（`agentapp/triage.py:207`），在建单分支之前被抢判为“服务政策”→ `product-consult`。越权第一轮本身正确拒绝且未泄露，失败发生在改为自有订单后无法建单。

### 5.3 补充与重复建单（1 个场景，3 个轮次）

- `SUPPLEMENT` 正则（`agentapp/service.py:26-29`）只覆盖“补充一下 / 再补充 / 补充说明 / 补充个 / 补充一点 / 补一句 / 忘说 / 漏说 / 还有个细节 / 再加一条 / 其实……”等，未覆盖“再登记一下”（第 2 轮）和“补充一个情况”（第 3 轮），两轮都落入 `create_ticket`。
- `create_ticket` 的幂等兜底依赖规范化全文哈希、关键词键和 `issues_similar`（`agentapp/tools.py:104-134`）；两次复述用词和句式差异大，相似度未达阈值，于是分别新建第 2、3 张工单。
- 第 4 轮“再补充一遍”命中了 `SUPPLEMENT`，走 `append_ticket_update` 且幂等正常，但追加对象已是第 3 张工单，因此失败是前两轮状态漂移的连锁结果，而非独立的新缺陷。
- 同义重复复用、取消/恢复、重启恢复、两个不同故障分别建单等其他售后用例均通过。

### 5.4 追问短答漏订单号（1 个场景）

`_skill_order_query` 在检测到订单号已出现在最近 4 条客服消息时改用短答模板（`agentapp/service.py:546-550`）。第 1 轮回复曾提到另一笔在办订单 `ZW20261118005`，第 2 轮客户明确改问该单时被误判为“已经告诉过”，短答只保留节点、进度和负责人，省略了订单号，导致回复 `contains` 失败并被复合上下文断言连带。工具调用、持久化订单号与无写入均正确，属于低严重度回复完整性缺陷。

## 6. 已知限制

- **样本小且轮次不独立**：30 场景 / 53 轮，类别仅 2–6 个场景；同一场景内多轮共享状态，Wilson 区间按独立观测近似，P95 bootstrap 也按轮次重采样，不能把区间当作严格独立置信区间。
- **非人类盲审**：起草与交叉复核均为独立上下文代理，状态仍待人类独立抽查；虽然开发侧在运行前未读取题面、运行后未改题重跑，仍不等于人工双盲。
- **全合成数据**：场景与租户夹具均为合成，不含真实客户对话、抓取投诉或个人信息；结论不外推到真实业务分布。
- **离线规则/词面候选**：主候选是规则分诊 + 词面混合检索，禁用网络/LLM API，未调用本地模型；本结果不度量 v5 LoRA 或在线 LLM 回复质量，也不构成“模型泛化能力”结论。
- **租户探针范围有限**：12 条、单一合成专属条目、直接调用检索层（未经过完整服务链路）；隔离率区间仍宽（[75.75%, 100%]）。
- **成本与延迟口径**：服务层进程内耗时，不含浏览器/HTTP、磁盘冷启动、预热和真实电表波动；本地成本只按预注册的 20 W 与 0.6 元/kWh 估算，未计硬件采购/折旧与远程服务费用。
- **未修复/未重测**：按协议本轮只报告原候选结果。上述缺陷若修复，必须形成新候选版本并同时报告新旧版本的盲测对照，不能覆盖本报告或修改已封存盲测集。
