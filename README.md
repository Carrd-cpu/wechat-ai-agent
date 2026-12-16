# 企业微信 AI 智能客服助手（模拟版）

一个可以现场演示的 **AI 客服 Agent**：模仿桌面微信的客服工作台，客户发消息后，Agent 会
**识别意图 → 命中 Skill → 调用工具 → 查知识库 / 查订单 / 开工单 → 生成回复**，遇到高风险问题自动转人工。

- 纯 Python 标准库 + 原生 HTML/CSS/JS，**运行时零第三方依赖**，不用联网也能跑演示
- 有 API Key 时走 OpenAI 兼容 function calling，没有则自动降级为离线规则引擎
- 右侧「Agent 运行轨迹」面板展示每一步执行过程
- 支持关键词规则路由（基线）和本地 Qwen3-1.7B-base JSON 路由；后者需要额外的训练环境
- 有自动化测试、冻结评测集与一条可复现的 QLoRA 技能路由训练链路
- 多租户登录 MVP：租户、用户、`admin`/`agent` 角色、HttpOnly Cookie 会话、CSRF 校验与租户级数据隔离

> 说明：本仓库原先主要是一个演示工程；当前分支完成了模块拆分、SQLite 状态持久化、
> 客户身份权限修复、自动化测试、路由评测基线，以及模板合成数据上的 QLoRA 试点实验。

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

> 运行只需要 Python 标准库（SQLite 也是标准库）。本地模型路由、训练和测试需要
> `G:\AI\LiteAgent\.venv` 环境，见下文。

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
├─ eval/                  旧版 40 条评测集、v2 草案、Schema、标注规范入口与校验脚本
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

模型输出固定 JSON：`skill`、`order_no`、`need_clarify`。需要在
`G:\AI\LiteAgent\.venv` 中安装 PyTorch（CUDA）、Transformers、PEFT、BitsAndBytes、Datasets、TRL。

### 接入远程大模型（原有功能）

在项目根目录新建 `.env` 或设置环境变量：

```ini
LLM_API_KEY=你的Key
```

`config.json` 默认指向 DeepSeek，任何 OpenAI 兼容接口都可以，修改 `base_url` 和 `model` 即可。

## 五、测试与评测

运行测试（使用含 pytest 的虚拟环境）：

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe -m pytest -q
```

当前有 40 个测试，覆盖路由基线、上下文追问、转人工暂停、持久化、限流、
跨客户工具调用防护、模型伪造客户 ID、密码哈希与校验、会话生命周期、登录/Cookie 会话、
CSRF 校验、多租户数据隔离、admin/agent 角色权限、未知客户校验，以及数据格式/重复/泄漏检查。

路由评测：

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router rules
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router local_llm --model-dir G:\AI\models\Qwen3-1.7B-base
```

当前 40 条冻结用例结果：

| 路由 | Skill accuracy | Order-no accuracy | Parse errors |
|---|---:|---:|---:|
| `rules` 关键词基线 | 36/40 = 90.0% | 3/3 = 100% | 0 |
| `local_llm` 原始 Qwen3-1.7B-base | 34/40 = 85.0% | 3/3 = 100% | 0 |
| `qwen_lora_v1`（旧版按行切分训练） | 40/40 = 100.0% | 3/3 = 100% | 0 |
| `qwen_lora_v2`（修复泄漏后按模板组切分重训） | 39/40 = 97.5% | 3/3 = 100% | 0 |
| `qwen_lora_v3`（补齐 clarify/handoff 数据后重训） | 39/40 = 97.5% | 3/3 = 100% | 0 |
| `qwen_lora_v4`（补充口语化客服数据后） | 38/40 = 95.0% | 3/3 = 100% | 0 |

**重要限制**：训练数据由模板合成、旧测试集只有 40 条；修复训练/验证切分泄漏后重训的 v2/v3 适配器在旧测试集上都是 97.5%，
仍只能证明训练与评测链路可复现，不能证明在真实业务分布上的泛化提升。详见 [eval/README.md](eval/README.md) 和 [training/README.md](training/README.md)。

### 数据标注规范与 v2 草案

- 标注规范：[docs/annotation_guidelines.md](docs/annotation_guidelines.md)（标签优先级、否定语义、订单号、need_clarify、切分与质检流程）
- v2 Schema：`eval/schema_v2.json`
- v2 测试集草案：`eval/dev-set-v2.jsonl`，50 条，**当前全部为 `review_status=pending`，尚未人工复核，也未冻结**；已用于初步错误分析，后续应作为 dev/开发集
- v3 测试集（**已冻结**）：`eval/test-set-v3.jsonl`，95 条，全部 `review_status=reviewed`，冻结清单 `eval/test-set-v3.manifest.json`，SHA256 `1785e7994b3c27446caf78003b428bec86a0317c6a6037c6ab68c8cccc78bd4a`；冻结前未用于训练、未查看模型错误，包含客服边界（问候、道谢、暂缓联系、收尾）和 15 条网上离谱客服提问改编的鲁棒性用例
- 泄漏检查脚本：`eval/validate_dataset.py`（可检查 train/dev/test 的格式、重复、跨切分高相似度、`template_group` 泄漏，并输出 SHA256）

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\validate_dataset.py `
  --train training\data\routing_train.jsonl `
  --dev training\data\routing_val.jsonl `
  --test eval\dev-set-v2.jsonl
```

校验结果：**0 errors**；v3 测试集已冻结为 `reviewed`，当前仅提示 50 条 v2 dev 草案仍为 `pending`，以及同一输入在不同 `last_order_no` 上下文下重复出现在同一集合内。该检查还发现并修复了旧版训练/验证集按行随机切分导致的模板泄漏——现在按 `template_group` 分组切分为 537 条 train / 53 条 dev。校验脚本也兼容旧 v1 格式，并支持 `--extra` 追加参考数据集（例如 v2 dev、旧 v1 测试集）。

在 50 条 v2 草案上的初步评测（草案尚未人工复核，结果仅作开发参考）：

| 路由 | Skill accuracy | Need-clarify accuracy |
|---|---:|---:|
| 规则基线 | 32/50 = 64.0% | 48/50 = 96.0% |
| 原始 Qwen3-1.7B-base | 36/50 = 72.0% | 47/50 = 94.0% |
| QLoRA v2 | 46/50 = 92.0% | 48/50 = 96.0% |
| QLoRA v3（补充 clarify/handoff 数据后） | 47/50 = 94.0% | 50/50 = 100.0% |
| QLoRA v4（补充口语化客服数据后） | 48/50 = 96.0% | 49/50 = 98.0% |

LoRA v2 在换到措辞更独立的新草案后从 97.5% 降到 92.0%；针对 `need_clarify=true`、法务/退款/解约/投诉升级等缺口扩充训练数据后，v3 在 dev 草案上升到 94.0%，`need_clarify` 达到 100%。v4 进一步补入口语化表达后，dev 草案升到 96.0%，但 v1 测试集从 97.5% 降到 95.0%；v4 的 v2 dev 错误为 `智能客服把我们的产品价格说错了`（售后→产品）和 `退款怎么办，我要申请退款`（人工→售后，且 need_clarify 误判），v1 错误为 `机器人答错价格了，怎么处理`（售后→产品）和 x01（人工→售后）。这是数据扩充的混合结果，不能只看单一分数选模型。由于已经查看过草案错误，这 50 条应作为 dev 集。

### 冻结 v3 测试集最终结果（95 条）

`eval/test-set-v3.jsonl` 已冻结为最终测试集（`review_status=reviewed`，manifest SHA256 见 `eval/test-set-v3.manifest.json`）。

| 路由 | Skill accuracy | Order-no accuracy | Need-clarify accuracy | Parse errors |
|---|---:|---:|---:|---:|
| `rules` 关键词基线 | 53/95 = 55.8% | 8/8 = 100% | 87/95 = 91.6% | 0 |
| `Qwen3-1.7B-base` 原始模型 | 65/95 = 68.4% | 6/8 = 75.0% | 82/95 = 86.3% | 0 |
| `LoRA-adapter-v2` | 80/95 = 84.2% | 8/8 = 100% | 87/95 = 91.6% | 0 |
| `LoRA-adapter-v3` | 87/95 = 91.6% | 7/8 = 87.5% | 92/95 = 96.8% | 0 |
| `LoRA-adapter-v4` | **89/95 = 93.7%** | 8/8 = 100% | 95/95 = 100% | 0 |

`LoRA-adapter-v4` 在冻结 v3 上最高；它的 6 个错误是：`订单……负责人`/`产品名称` 两个订单问法、`你是真人还是机器人`、`把客服机器人嫁给法海`、`软盘插不进去` 三个荒诞问题、以及 `客服把合同金额说错了，客户很生气，直接要投诉`。这说明 v4 的常规类别和 `need_clarify` 表现更好，但订单追问、荒诞边界和投诉+售后重叠仍是残余问题；同时这仍是一套模板合成训练数据和小规模测试集，不能据此宣称真实生产泛化能力。

## 六、QLoRA 实验

完整说明见 [training/README.md](training/README.md)。摘要：

- 基础模型：`Qwen/Qwen3-1.7B-base`
- 4-bit NF4 QLoRA，`r=16`，`alpha=32`，目标模块覆盖常见线性层
- 537 条模板合成训练样本（按 `template_group` 分组切分；53 条验证；其中 `need_clarify=true` 为 train 39 / val 0），2 epochs，135 优化步
- 峰值显存约 3.14 GiB，耗时约 766 秒（RTX 4070 Laptop 8GB）
- 适配器保存在 `training/outputs/LoRA-adapter-v4/`，未提交 Git
- 训练数据新增：售后工单缺详情（clarify=true）、法务/退款/解约/投诉升级、产品可靠性/能力咨询、否定转人工变体，以及 v4 的口语化/短句/错别字风格客服表达

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe training\train_qlora.py `
  --model-dir G:\AI\models\Qwen3-1.7B-base `
  --train-file training\data\routing_train.jsonl `
  --output-dir training\outputs\LoRA-adapter-v4 `
  --epochs 2 --max-length 512
```

## 七、面试时可以这样讲

**这个项目是什么**

> 一个可运行的 AI 客服 Agent 演示：含 Skill 路由、工具调用、规则兜底、会话持久化、人工接管和前端工作台。
> 我在此基础上完成了模块化重构、客户身份权限修复、多租户登录 MVP、40 个自动化测试、
> 数据格式/泄漏检查、40 条旧评测集和 50 条待复核 v2 草案，并跑通了 Qwen3-1.7B-base 的 QLoRA 技能路由微调与前后对比实验。

**为什么规则系统还不够**

> 规则基线在 40 条测试集上达到 90%，但错误集中在“开票/负责人”等词表覆盖不到的表达、
> “人工智能”误触发人工，以及“不要转人工”这类否定语义。原始 Qwen3-1.7B-base 零样本是 85%，
> 两者错误模式不同；QLoRA 在旧测试集上从 85% 提升到 97.5%（早期版本曾到 100%，但后来发现训练/验证切分泄漏并修复），
> 在作为 dev 的 v2 草案上从 92% 提升到 94%，补齐了 need_clarify 和法务/退款/解约的人工接管样本；
> 口语化扩充的 v4 在 dev 上到 96%，在冻结 v3 测试集上为 93.7%（89/95），优于规则 55.8%、原始模型 68.4%、LoRA v2 84.2%、LoRA v3 91.6%；我明确知道这仍来自模板合成训练数据和 95 条小规模测试集，没有多种子与统计显著性检验，不能把这当成真实生产泛化结论。

**安全与多租户**

> 我给项目做了多租户 MVP：租户、用户、admin/agent 角色、PBKDF2 密码哈希、HttpOnly Cookie 会话和
> 写请求 CSRF 校验。客户、订单、知识库、会话、工单都按 tenant_id 隔离；模型在工具参数里伪造的
> customer_id 会被忽略，服务端始终使用登录上下文。40 个测试里有跨租户隔离和角色越权用例。
> 我也清楚它不是完整生产鉴权：还缺登录限流、审计、MFA、SSO 和找回密码。

**边界与不足**

> 知识库仍是关键词 + 二元组检索；没有向量检索；SQLite 只适合单机演示；
> 认证是开发/演示级 MVP，不是生产身份系统；
> 训练数据是模板合成的小规模试点，旧评测集只有 40 条，新版 50 条测试集仍是待人工复核的草案；本地模型路由默认关闭，需要额外 GPU 环境。

## 八、已知限制

- 多租户认证是开发/演示级 MVP：无登录限流/锁定、无找回密码和邮箱验证、无 MFA/SSO、无审计日志
- 默认演示账号密码为公开示例，部署前必须修改；Cookie 在本地 HTTP 下未启用 Secure
- 会话/工单使用 SQLite，但整套服务仍定位为单机演示，不是生产部署
- 本地模型路由和 QLoRA 训练需要单独的训练环境；默认演示不依赖这些包
- 离线回复仍是模板；知识库是关键词检索
- 当前微调与评测是小规模试点，不能写成已取得真实场景显著提升
