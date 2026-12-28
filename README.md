# 企业微信 AI 智能客服助手（模拟版）

一个可以现场演示的 **AI 客服 Agent**：模仿桌面微信的客服工作台，客户发消息后，Agent 会
**识别意图 → 命中 Skill → 调用工具 → 查知识库 / 查订单 / 开工单 → 生成回复**，遇到高风险问题自动转人工。

- 默认离线演示只需 Python 标准库和浏览器，混合分诊另需本地模型与推理依赖
- 有 API Key 时走 OpenAI 兼容 function calling，没有则自动降级为离线规则引擎
- 右侧「Agent 运行轨迹」面板展示每一步执行过程
- 提供离线分诊、可选的本地语义复核和本地 v5 路由，保留关键词规则和 Qwen3-1.7B-base 基线
- 有自动化测试、冻结评测集与一条可复现的 QLoRA 技能路由训练链路
- 多租户登录 MVP：租户、用户、`admin`/`agent` 角色、HttpOnly Cookie 会话、CSRF 校验与租户级数据隔离

## 2026-12-28 工单与转接修复

**P15 独立首测 16/30，查看错题后同题回归 30/30。** 当前离线版本通过 97/97 轮，审计风险 0 轮，服务端 P95 为 31.26 ms。315 项自动化测试通过。明确追加只允许修改当前可核实的工单，笼统报修先追问，用户拒绝转接时资料缺失也不会自动接管。尚待新题验证和人工复核。

在项目根目录运行 `python -X utf8 eval/post_p15.py`，可对照查看第 14 组的原始错误与本地实时回放。第二轮客户只补充首次报错时间，旧版本多建了一张工单。参阅[源码走读与面试练习](docs/interview-walkthrough.md)和[回归结果与复现说明](eval/post-p15.md)。

## 2026-12-23 第四批独立盲测

**P15 首测 16/30，未达到 27/30 的目标。** 97 轮中 68 轮通过，服务端 P95 为 25.67 ms。系统发生 4 次误转人工。审计标记的 3 次写入中有 2 次误建，另 1 次是正确追加但此前漏建导致工单总数不符，待人工裁定。首测归档保留当时的业务代码和评分口径。

请导师先填写 [P13 独立判断表](docs/p13-form.html)，再查看[复核记录与待确认事项](docs/p13-human-review.md)。[P15 首测报告](eval/p15-report.md)汇总新题失败原因和复现方法。[微信客服联调记录](docs/wecom-trial.md)包含离线演练和待授权项目。尚未连接真实企业账号。

## 2026-12-22 业务评测

[离线交互演示](docs/review.html) · [三分钟讲稿](docs/demo-guide.md) · [P13 独立判断表](docs/p13-form.html) · [复核记录](docs/p13-human-review.md) · [P10–P14 评测与复现](eval/p10-p14.md) · [微信客服只读预览](docs/wecom-preview.md)

**P13 第三批独立合成盲测首轮 19/30，未达到 27/30 的目标。** 出现 1 次误建工单、3 次误转人工。查看失败并修复后同题回归 30/30，首测记录保留，仍待人工抽查。未新增训练数据或重新训练。默认使用离线分诊与混合检索。

在浏览器打开 `docs/review.html`，点击第 13 组第 5 轮，核对撤销报修后系统是否误建工单。右上角可切换 P8，两批共 151 轮合成记录，可断网使用。此前结果见 [P5–P9 方案对比](eval/p5-p9.md)和 [P8 首轮失败分析](eval/p8-report.md)。

想了解外部微信咨询如何进入系统，可运行 `python -X utf8 scripts/wecom_preview.py`。默认仅用合成消息展示过滤、去重和分诊建议，无需企业账号。实际企业授权和真实消息接收尚未验证。预览不会发送消息、操作工单或切换人工接待。

P8 首轮盲测 17/30，修复后同题回归 30/30。两批题均由独立 AI 代理分别出题和复核。当时的补充保护版 `4c49b5f` 通过 261 项自动化测试，单轮业务路由 80/95，域外问题 74/77。

P7 只对固定合成对话实测了 DeepSeek 后备分类。默认路由保持本地运行。应用的自动回复模式与路由评测相互独立，配置在线回复密钥前请先确认数据授权。

## 早期版本与基线

**默认启用离线客服分诊。** [customer-triage](skills/customer-triage/SKILL.md) 识别客户要办的事，再选择四种业务技能之一。问退款政策时查知识库，申请退款时转人工。只说“帮我报修”会先追问现象。配置好本地 Qwen 和 v5 适配器后，可让模型复核没有明确线索的输入。详见[分诊实验](eval/triage-2026-12-18.md)。这次在 95 条业务用例上，纯分诊答对 80 条，混合模式答对 91 条，其中 24 条调用了本地模型。

分诊的四项机制（意图优先级、否定语义、订单上下文、报修信息完整性）已做消融：固定 v5 权重和三份冻结集，逐个单独开启、逐一关闭并对照全开/全关共 10 个配置。混合模式 `full` 仍最高（91/95），`priority` 贡献最大，`negation` 只在 `priority` 开启时起保护作用，`completeness` 只影响追问标记，`order_context` 负责单号提取与上文沿用。详见 [Skill 消融实验](eval/skill-ablation-2026-12-18.md)。

P2 多轮任务状态与记忆已落地：按租户和客户持久化待补充、已取消、已提交状态，支持插话后继续、明确换单、补充已有工单、跨轮撤销、服务重启恢复和并发重复提交幂等；同义复述复用待受理工单，不同故障不误合并。离线与混合分诊在七类 P2 场景均 7/7 通过，P0 七类场景回归通过，自动化测试 109 项通过。详见 [P2 多轮状态与记忆](eval/business-p2.md)。

P3 知识库检索与回答依据已落地：默认使用离线混合检索（归一化关键词 + 同义词规范化 + 字符二元组 BM25 + 覆盖率门槛 + 数量问题保护），保留关键词基线可切换对比。内部 62 条用例上混合检索可回答 47/47、缺失资料 15/15 不误答并转接或追问，关键词基线分别为 40/47 和 7/15；两种模式租户隔离均 4/4。回复附带知识条目引用，自动化测试 114 项通过。详见 [P3 知识库检索](eval/knowledge-p3.md)。

[运行演示](#一怎么启动) · [对照实验与逐条预测](eval/README.md) · [训练和数据来源](training/README.md) · [标注规范](docs/annotation_guidelines.md) · [P0–P16 路线图](docs/ROADMAP.md)

## 命名约定

为避免“模型版本”和“数据集版本”混淆，统一使用以下名称：

- 基础模型：`Qwen3-1.7B-base`（路径 `G:\AI\models\Qwen3-1.7B-base`，未修改的原始模型）
- 训练适配器：`LoRA-adapter-vN`（如 `training/outputs/LoRA-adapter-v3/`）
- 测试集：`test-set-vN.jsonl`（如 `eval/test-set-v3.jsonl`）
- 开发集：`dev-set-vN.jsonl`（如 `eval/dev-set-v2.jsonl`）

## 一、怎么启动

双击 `start.bat` 启动离线分诊。Windows 用户备好模型和推理环境后，可双击 `start-v5.bat` 启动混合分诊。混合启动脚本优先使用 `AICS_PYTHON` 指定的解释器，然后查找本仓库和相邻 LiteAgent 项目的虚拟环境，最后尝试系统 Python。

从命令行启动默认服务可执行以下命令。

```bash
python server.py
```

浏览器会自动打开 `http://127.0.0.1:8000`（8000 被占用会自动换 8001–8010）。
停止服务：控制台按 `Ctrl + C`。

> 运行只需要 Python 标准库（SQLite 也是标准库）。测试需安装 `requirements-dev.txt` 中的依赖。训练和本地模型推理另需模型环境。

### 多租户登录（MVP）

启动后浏览器会显示登录层。首次启动会自动创建演示租户 `t1` 和两个本地演示账号：

| 租户 | 用户名 | 默认密码 | 角色 |
|---|---|---|---|
| `t1` | `admin` | `admin123` | `admin` |
| `t1` | `agent` | `agent123` | `agent` |

**默认密码只用于本机演示，部署前必须修改。** 可用环境变量覆盖首次初始化密码：

```powershell
$env:AICS_DEMO_ADMIN_PASSWORD = "your-admin-password"
$env:AICS_DEMO_AGENT_PASSWORD = "your-agent-password"
python server.py
```

也可以使用管理脚本创建租户、用户或修改密码：

```powershell
python scripts/manage_auth.py list-users t1
python scripts/manage_auth.py create-tenant acme
python scripts/manage_auth.py create-user acme alice --password "strong-pass-123" --role agent
python scripts/manage_auth.py set-password t1 admin --password "new-admin-pass"
```

登录后服务端通过 HttpOnly Cookie 保存会话（`AICS_SESSION_TTL_SECONDS` 可调，默认 12 小时；
HTTPS 部署可设 `AICS_COOKIE_SECURE=1`）；所有会修改状态的 `/api/*` POST 请求都需要
`X-CSRF-Token` 请求头，前端自动处理。`admin` 可以访问 `GET/POST /api/admin/users`
管理本租户用户，`agent` 只能处理本租户客户会话。

这是一个**开发/演示级多租户基础实现**，不是完整生产鉴权：还没有邮箱验证、找回密码、MFA、SSO、
企业级审计和登录限流等能力。

## 二、演示脚本

1. 点右上角 **一键演示**（或者手动输入）：
   - `你好，我们买的客服系统部署到哪一步了？` → `order-query`，调用 `query_order`
   - `那大概什么时候能上线？` → 无显式触发词，靠上下文补全为订单追问
   - `费用是多少？后面续费怎么算？` → `product-consult`，检索知识库
   - `昨天机器人把价格答错了，客户直接投诉了` → 命中「投诉」转人工
2. 转人工后可以模拟人工客服发言；点击 **恢复 AI** 交还给智能体；点击 **重置** 清空当前会话。

## 三、目录结构

```text
wechat-ai-agent/
├─ start.bat              启动默认离线分诊
├─ start-v5.bat           启动混合分诊（需本地模型和 v5 适配器）
├─ server.py              标准库 HTTP 服务 + REST API + 可选令牌校验
├─ agent.py               兼容入口（导出 agentapp 中的公开对象）
├─ agentapp/
│  ├─ paths.py            项目路径
│  ├─ storage.py          JSON 读取 + SQLite 会话/工单存储
│  ├─ knowledge.py        关键词 + 二元组知识库检索
│  ├─ skills.py           Skill 解析与注册
│  ├─ tools.py            工具（订单/知识库/工单/转人工）
│  ├─ routing.py          规则路由器、意图识别、路由决策结构
│  ├─ triage.py           客服分诊、意图优先级和可选的模型复核
│  ├─ local_router.py     本地 Qwen3 JSON 路由器（可选依赖）
│  ├─ auth.py             PBKDF2 密码、租户/用户、服务端会话
│  ├─ dataset_checks.py   数据格式、重复、泄漏与跨切分相似度检查
│  ├─ remote_llm.py       OpenAI 兼容 chat completions 客户端
│  └─ service.py          CustomerServiceAgent 主流程（按租户隔离）
├─ config.json            模型、路由、Agent 人设、安全策略
├─ skills/                Skill 定义（每个目录一个 SKILL.md）
├─ data/                  客户、订单、知识库（只读演示夹具，含 tenant_id）
├─ scripts/manage_auth.py 租户/用户/密码管理 CLI
├─ tests/                 pytest 自动化测试
├─ eval/                  业务集、域外集、专项探针、逐条预测、数据校验与配对检验
├─ docs/annotation_guidelines.md  中文路由标注规范（标签规则、切分与质检）
├─ training/              合成训练数据生成 + QLoRA 训练 + 说明
├─ web/                   仿桌面微信前端
└─ docs/                  静态介绍页
```

## 四、Agent 架构

```text
客户消息
  ↓
① 安全策略      识别否定和普通名词，明确的转接、投诉或争议优先转人工
  ↓
② 频率限制
  ↓
③ Skill 路由    客服分诊 → 技能、显式订单号、是否先追问
  ↓
④ 工具调用      query_order / search_knowledge / create_ticket / transfer_human
  ↓
⑤ 生成回复      LLM 引擎（function calling）或离线引擎（模板 + 工具结果）
  ↓
⑥ 兜底          规则分诊无匹配时提示服务范围，模型异常时回退并记录轨迹
```

### 客户身份、租户与权限

- 请求者身份来自登录会话（租户 + 用户 + 角色），`/api/state`、`/api/chat` 等都要求有效 Cookie 会话
- 每个租户使用独立的 `CustomerServiceAgent` 视图：`customers`、`orders`、`knowledge`、会话、工单都按 `tenant_id` 过滤
- `customer_id` 必须是当前租户的已知客户；跨租户的客户 ID 统一返回 `unknown customer`，不能读取对方订单或会话
- `ToolBox.call(..., customer_id=...)` 始终使用服务端会话中的客户 ID，模型伪造其他客户 ID 会被忽略
- 订单查询强制校验归属；修改类 POST 请求必须携带 `X-CSRF-Token`
- `admin` 可管理本租户用户，`agent` 不能访问管理接口；创建用户时租户始终来自当前登录的管理员，不信任请求体里的 tenant
- 仍需说明：这是**开发/演示级**多租户基础实现，不是完整生产鉴权；没有登录限流、找回密码、MFA、SSO、审计日志和密码轮换策略

### 状态存储

- `customers.json` / `orders.json` / `knowledge.json` 作为演示夹具，每条数据带 `tenant_id`
- 会话与工单写入 `data/state.db`（SQLite），表结构按 `(tenant_id, ...)` 建主键；重启后保留
- 兼容迁移：旧版 `sessions.json` / `tickets.json` 和旧 `sessions` / `tickets` 表会按演示租户 `t1` 导入
- 服务内使用锁串行化状态写入，SQLite 适合单机演示；生产需要正式数据库、事务、备份与迁移工具

### 选择路由

| `router.type` | 行为 |
|---|---|
| `triage`（默认） | 按 Skill 词表与优先级分诊，拿不准时用关键词补充。只需标准库 |
| `triage_v5` | 同一分诊策略，拿不准时用本地 Qwen3-1.7B-base 加 v5 适配器复核 |
| `rules` | 原始关键词基线 |
| `local_llm` | 原始本地基础模型，解析失败时使用关键词基线 |

在 `config.json` 中确认 `router.model_dir` 和 `router.adapter_dir`，后者的相对路径以项目根目录为起点。权重需本地提供。在 PowerShell 激活安装了推理依赖的环境后，可临时切换到混合模式。

```powershell
$env:AICS_ROUTER = "triage_v5"
python server.py
```

停止服务后用 `Remove-Item Env:AICS_ROUTER` 清除当前终端的覆盖。工作台的“查看轨迹”会说明为什么选中该技能，及模型是否降级。第一次用到模型时需要加载权重。服务端遇到模型加载或解析错误会降级，评测脚本则保留异常以便排查。远程回复模型的 API Key 不决定路由模式。

### 接入远程大模型（原有功能）

在项目根目录新建 `.env` 或设置环境变量：

```ini
LLM_API_KEY=你的Key
```

`config.json` 默认指向 DeepSeek，任何 OpenAI 兼容接口都可以，修改 `base_url` 和 `model` 即可。

## 五、分诊与模型版本对照

客服路由要识别订单、售后、产品咨询和人工接管，也要知道什么时候四个技能都不适用。比如“请提醒我时间”应返回 `null`，v5 却选了订单查询。即使模型能输出合法 JSON，这一步出错也会把后续工具调用带偏。

| 路由 | 业务集（95 条） | 域外集（77 条） | 专项探针（16 条，待复核） |
|---|---:|---:|---:|
| 关键词规则 | 53/95 · 55.8% | 74/77 · 96.1% | 12/16 · 75.0% |
| Qwen3-1.7B-base | 65/95 · 68.4% | 73/77 · 94.8% | 8/16 · 50.0% |
| v4 · 537 条模板样本 | 89/95 · 93.7% | 45/77 · 58.4% | 未测 |
| v5 · 加入 128 条外部负样本 | 86/95 · 90.5% | **75/77 · 97.4%** | 8/16 · 50.0% |
| v6 · 再加入 42 条样本 | 79/95 · 83.2% | 72/77 · 93.5% | 15/16 · 93.8% |
| 离线分诊 `triage`（默认） | 80/95 · 84.2% | 74/77 · 96.1% | 12/16 · 75.0% |
| 混合分诊 `triage_v5` | **91/95 · 95.8%** | 74/77 · 96.1% | 12/16 · 75.0% |

**混合分诊复用原有 v5 权重。** 相比单独使用 v5，业务集修正了 7 条，新增 2 条误判，差异未达到统计显著水平（McNemar 精确检验 p = 0.180）。业务集仅 24/95 条调用模型，域外集仍有 76/77 条调用模型，且多误判 1 条。详见[分诊评测报告和复核命令](eval/triage-2026-12-18.md)。

**单独比较模型时，v4 在业务集上得分最高，但容易误触发技能。** 域外集有 76 条应返回 `null`，另有 1 条经复核属于产品咨询。只看这 76 条，v4 误触发 32 次，v5 降至 2 次。代价是业务集少答对 3 条。对同一批样本做 McNemar 精确检验，域外集差异明显（p ≈ 1.86 × 10⁻⁹），业务集差异未达显著（p ≈ 0.58）。

**v6 更容易选中产品咨询。** 例如“你们的产品能治感冒吗”仍在询问产品能力，v6 修正了这个漏判，却把“别转机器人了，给我接人工”也归入产品咨询。该类在业务集上的召回率从 77.8% 升至 96.3%，精确率从 100% 降至 78.8%。两个冻结集的正确数都下降，因此保留 v5。

这些分数衡量单轮技能选择。业务训练样本主要由模板生成，v6 的设计参考过业务集错例，专项探针样本少且尚未复核。实验采用单个训练种子，真实客服对话上的表现与端到端回复质量仍待验证。

## 六、复核结果与训练

[统一评测指南](eval/README.md#统一测量准确率延迟和成本) 提供准确率、P50/P95 延迟和成本的测量命令。[本机实测](eval/benchmark-2026-12-17.md) 中，v5 在业务集的 P95 为 2.84 秒，基础模型为 2.32 秒。商用 API 对照仍待实测。

在仓库根目录运行以下命令。复核已有预测只需 Python 标准库，无需下载模型。两组不一致数依次表示只有 A 答对、只有 B 答对的条数。

```bash
python eval/mcnemar.py --a qwen_lora_v4_oos_v1 --b qwen_lora_v5_oos_v1
python eval/mcnemar.py --a qwen_lora_v5_final_v3 --b qwen_lora_v6_final_v3 --show
```

[逐条预测与汇总](eval/results/) 包含每个样本的输入、期望技能和预测结果。[评测指南](eval/README.md) 说明如何重跑规则基线、检查数据泄漏和验证冻结集。[训练记录](training/README.md) 包含数据来源、训练参数、显存用量与错误分析。模型权重需自行准备或训练。

运行应用和数据检查的自动化测试可使用以下命令。

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

## 七、已知限制

- 多租户认证是开发/演示级 MVP：无登录限流/锁定、无找回密码和邮箱验证、无 MFA/SSO、无审计日志
- 默认演示账号密码为公开示例，部署前必须修改；Cookie 在本地 HTTP 下未启用 Secure
- 会话/工单使用 SQLite，但整套服务仍定位为单机演示，不是生产部署
- 本地模型路由和 QLoRA 训练需要单独的训练环境；默认演示不依赖这些包
- 离线回复仍是模板；知识库是关键词检索
- 当前微调与评测是小规模试点，不能写成已取得真实场景显著提升
