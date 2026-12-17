# 企业微信 AI 智能客服助手（模拟版）

一个可以现场演示的 **AI 客服 Agent**：模仿桌面微信的客服工作台，客户发消息后，Agent 会
**识别意图 → 命中 Skill → 调用工具 → 查知识库 / 查订单 / 开工单 → 生成回复**，遇到高风险问题自动转人工。

- 纯 Python 标准库 + 原生 HTML/CSS/JS，**运行时零第三方依赖**，不用联网也能跑演示
- 有 API Key 时走 OpenAI 兼容 function calling，没有则自动降级为离线规则引擎
- 右侧「Agent 运行轨迹」面板展示每一步执行过程
- 支持关键词规则路由（基线）和本地 Qwen3-1.7B-base JSON 路由；后者需要额外的训练环境
- 有自动化测试、冻结评测集与一条可复现的 QLoRA 技能路由训练链路
- 多租户登录 MVP：租户、用户、`admin`/`agent` 角色、HttpOnly Cookie 会话、CSRF 校验与租户级数据隔离

**默认演示使用关键词路由。** 本地 QLoRA 实验研究的是客服收到一句话后该调用哪个技能。首选适配器 v5 在 95 条业务用例中判对 86 条，在 77 条域外评测用例中判对 75 条。服务端当前只向本地路由器传入基础模型路径，复现适配器结果请使用 [评测脚本](eval/README.md)。

[运行演示](#一怎么启动) · [对照实验与逐条预测](eval/README.md) · [训练和数据来源](training/README.md) · [标注规范](docs/annotation_guidelines.md)

## 命名约定

为避免“模型版本”和“数据集版本”混淆，统一使用以下名称：

- 基础模型：`Qwen3-1.7B-base`（路径 `G:\AI\models\Qwen3-1.7B-base`，未修改的原始模型）
- 训练适配器：`LoRA-adapter-vN`（如 `training/outputs/LoRA-adapter-v3/`）
- 测试集：`test-set-vN.jsonl`（如 `eval/test-set-v3.jsonl`）
- 开发集：`dev-set-vN.jsonl`（如 `eval/dev-set-v2.jsonl`）

## 一、怎么启动

双击 `start.bat`，或在当前目录执行：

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
├─ start.bat              一键启动
├─ server.py              标准库 HTTP 服务 + REST API + 可选令牌校验
├─ agent.py               兼容入口（导出 agentapp 中的公开对象）
├─ agentapp/
│  ├─ paths.py            项目路径
│  ├─ storage.py          JSON 读取 + SQLite 会话/工单存储
│  ├─ knowledge.py        关键词 + 二元组知识库检索
│  ├─ skills.py           Skill 解析与注册
│  ├─ tools.py            工具（订单/知识库/工单/转人工）
│  ├─ routing.py          规则路由器、意图识别、路由决策结构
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
① 安全策略      命中「投诉 / 律师 / 人工」等关键词 → 直接转人工
  ↓
② 频率限制
  ↓
③ Skill 路由    RuleRouter 或 LocalModelRouter（可选）→ 技能 + 订单号
  ↓
④ 工具调用      query_order / search_knowledge / create_ticket / transfer_human
  ↓
⑤ 生成回复      LLM 引擎（function calling）或离线引擎（模板 + 工具结果）
  ↓
⑥ 兜底          查不到 / 没命中 → 不编造，带上下文转人工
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

### 本地模型路由（可选）

默认 `config.json` 的 `router.type` 是 `rules`，保证零依赖演示。
要启用本地模型：

```json
"router": {
  "type": "local_llm",
  "model_dir": "G:/AI/models/Qwen3-1.7B-base"
}
```

本地路由器输出 `skill`、`order_no` 和 `need_clarify`。请将示例路径换成本地模型目录。远程模型负责生成回复和调用工具，设置 API Key 后技能路由仍由 `router.type` 控制。

### 接入远程大模型（原有功能）

在项目根目录新建 `.env` 或设置环境变量：

```ini
LLM_API_KEY=你的Key
```

`config.json` 默认指向 DeepSeek，任何 OpenAI 兼容接口都可以，修改 `base_url` 和 `model` 即可。

## 五、为什么保留 v5

客服路由要识别订单、售后、产品咨询和人工接管，也要知道什么时候四个技能都不适用。比如“请提醒我时间”应返回 `null`，v5 却选了订单查询。即使模型能输出合法 JSON，这一步出错也会把后续工具调用带偏。

| 路由 | 业务集（95 条） | 域外集（77 条） | 专项探针（16 条，待复核） |
|---|---:|---:|---:|
| 关键词规则 | 53/95 · 55.8% | 74/77 · 96.1% | 12/16 · 75.0% |
| Qwen3-1.7B-base | 65/95 · 68.4% | 73/77 · 94.8% | 8/16 · 50.0% |
| v4 · 537 条模板样本 | 89/95 · 93.7% | 45/77 · 58.4% | 未测 |
| **v5 · 加入 128 条外部负样本** | **86/95 · 90.5%** | **75/77 · 97.4%** | **8/16 · 50.0%** |
| v6 · 再加入 42 条样本 | 79/95 · 83.2% | 72/77 · 93.5% | 15/16 · 93.8% |

**v4 在业务集上得分最高，但容易误触发技能。** 域外集有 76 条应返回 `null`，另有 1 条经复核属于产品咨询。只看这 76 条，v4 误触发 32 次，v5 降至 2 次。代价是业务集少答对 3 条。对同一批样本做 McNemar 精确检验，域外集差异明显（p ≈ 1.86 × 10⁻⁹），业务集差异未达显著（p ≈ 0.58）。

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
