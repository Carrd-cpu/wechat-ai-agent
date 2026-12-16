# 企业微信 AI 智能客服助手（模拟版）

一个可以现场演示的 **AI 客服 Agent**：模仿桌面微信的客服工作台，客户发消息后，Agent 会
**识别意图 → 命中 Skill → 调用工具 → 查知识库 / 查订单 / 开工单 → 生成回复**，遇到高风险问题自动转人工。

- 纯 Python 标准库 + 原生 HTML/CSS/JS，**运行时零第三方依赖**，不用联网也能跑演示
- 有 API Key 时走 OpenAI 兼容 function calling，没有则自动降级为离线规则引擎
- 右侧「Agent 运行轨迹」面板展示每一步执行过程
- 支持关键词规则路由（基线）和本地 Qwen3-1.7B JSON 路由；后者需要额外的训练环境
- 有自动化测试、冻结评测集与一条可复现的 QLoRA 技能路由训练链路

> 说明：本仓库原先主要是一个演示工程；当前分支完成了模块拆分、SQLite 状态持久化、
> 客户身份权限修复、自动化测试、路由评测基线，以及模板合成数据上的 QLoRA 试点实验。

## 一、怎么启动

双击 `start.bat`，或在当前目录执行：

```bash
python server.py
```

浏览器会自动打开 `http://127.0.0.1:8000`（8000 被占用会自动换 8001–8010）。
停止服务：控制台按 `Ctrl + C`。

> 运行只需要 Python 标准库（SQLite 也是标准库）。本地模型路由、训练和测试需要
> `G:\AI\LiteAgent\.venv` 环境，见下文。

### 可选：工作台访问令牌

默认本机演示零配置启动（`WORKSPACE_TOKEN` 未设置时不校验令牌）。
需要限制 API 访问时：

```powershell
$env:WORKSPACE_TOKEN = "your-secret-token"
python server.py
```

然后打开 `http://127.0.0.1:8000/?token=your-secret-token`。前端会把令牌放进
`X-Workspace-Token` 请求头；直接请求 API 也可以使用 `X-Workspace-Token` 请求头或 `?token=` 查询参数。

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
│  ├─ remote_llm.py       OpenAI 兼容 chat completions 客户端
│  └─ service.py          CustomerServiceAgent 主流程
├─ config.json            模型、路由、Agent 人设、安全策略
├─ skills/                Skill 定义（每个目录一个 SKILL.md）
├─ data/                  客户、订单、知识库（只读演示夹具）
├─ tests/                 pytest 自动化测试
├─ eval/                  40 条冻结路由用例 + 评测脚本 + 结果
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

### 客户身份与权限

- `customer_id` 来自服务端会话（`server.py` 校验已知客户），不信任模型在工具参数里生成的 `customer_id`
- `ToolBox.call(..., customer_id=...)` 始终使用服务端传入的 `customer_id`，模型伪造其他客户 ID 会被忽略
- 订单查询强制校验归属；`/api/*` 可选用 `WORKSPACE_TOKEN` 保护
- 仍需说明：这是一个**单工作台演示**，不是多租户生产鉴权；真实场景应接入登录、RBAC 和审计

### 状态存储

- `customers.json` / `orders.json` / `knowledge.json` 作为演示夹具
- 会话与工单写入 `data/state.db`（SQLite），重启后保留；旧版 `sessions.json` / `tickets.json` 会在首次启动时迁移
- 服务内使用锁串行化状态写入，适合单机演示；生产需要迁移到正式数据库和事务设计

### 本地模型路由（可选）

默认 `config.json` 的 `router.type` 是 `rules`，保证零依赖演示。
要启用本地模型：

```json
"router": {
  "type": "local_llm",
  "model_dir": "G:/AI/models/Qwen3-1.7B"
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

当前有 21 个测试，覆盖路由基线、上下文追问、转人工暂停、持久化、限流、
跨客户工具调用防护、模型伪造客户 ID、API 令牌鉴权和未知客户校验。

路由评测：

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router rules
G:\AI\LiteAgent\.venv\Scripts\python.exe eval\run_eval.py --router local_llm --model-dir G:\AI\models\Qwen3-1.7B
```

当前 40 条冻结用例结果：

| 路由 | Skill accuracy | Order-no accuracy | Parse errors |
|---|---:|---:|---:|
| `rules` 关键词基线 | 36/40 = 90.0% | 3/3 = 100% | 0 |
| `local_llm` 原始 Qwen3-1.7B | 34/40 = 85.0% | 3/3 = 100% | 0 |
| `qwen_lora_v1`（模板合成数据微调） | 40/40 = 100.0% | 3/3 = 100% | 0 |

**重要限制**：训练数据由模板合成、测试集只有 40 条，微调后的 100% 只能证明训练与评测链路可复现，
不能证明在真实业务分布上的泛化提升。详见 [eval/README.md](eval/README.md) 和 [training/README.md](training/README.md)。

## 六、QLoRA 实验

完整说明见 [training/README.md](training/README.md)。摘要：

- 基础模型：`Qwen/Qwen3-1.7B`
- 4-bit NF4 QLoRA，`r=16`，`alpha=32`，目标模块覆盖常见线性层
- 293 条模板合成训练样本，2 epochs，74 优化步
- 峰值显存约 3.14 GiB，耗时约 337 秒（RTX 4070 Laptop 8GB）
- 适配器保存在 `training/outputs/qwen3_1.7b_lora_v1/`，未提交 Git

```powershell
G:\AI\LiteAgent\.venv\Scripts\python.exe training\train_qlora.py `
  --model-dir G:\AI\models\Qwen3-1.7B `
  --train-file training\data\routing_train.jsonl `
  --output-dir training\outputs\qwen3_1.7b_lora_v1 `
  --epochs 2 --max-length 512
```

## 七、面试时可以这样讲

**这个项目是什么**

> 一个可运行的 AI 客服 Agent 演示：含 Skill 路由、工具调用、规则兜底、会话持久化、人工接管和前端工作台。
> 我在此基础上完成了模块化重构、客户身份权限修复、21 个自动化测试、40 条冻结评测集，
> 并跑通了 Qwen3-1.7B 的 QLoRA 技能路由微调与前后对比实验。

**为什么规则系统还不够**

> 规则基线在 40 条测试集上达到 90%，但错误集中在“开票/负责人”等词表覆盖不到的表达、
> “人工智能”误触发人工，以及“不要转人工”这类否定语义。原始 Qwen3-1.7B 零样本是 85%，
> 两者错误模式不同；QLoRA 试点把测试集做到 100%，但我明确知道这来自模板合成数据，
> 下一步需要更独立的数据集和多种子实验，不能把这当成泛化结论。

**安全边界**

> Agent 工具调用中的 `customer_id` 不能由模型控制，服务端强制使用会话中的身份；
> 订单查询校验归属。API 可选启用工作台令牌。当前仍是单机演示，不是完整生产鉴权。

**边界与不足**

> 知识库仍是关键词 + 二元组检索；没有向量检索；没有多租户登录与审计；
> 训练数据是模板合成的小规模试点，评测集只有 40 条；本地模型路由默认关闭，需要额外 GPU 环境。

## 八、已知限制

- 会话/工单使用 SQLite，但整套服务仍定位为单机演示，不是生产部署
- 本地模型路由和 QLoRA 训练需要单独的训练环境；默认演示不依赖这些包
- 离线回复仍是模板；知识库是关键词检索
- 当前微调与评测是小规模试点，不能写成已取得真实场景显著提升
