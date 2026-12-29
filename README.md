# Hindsight 本地部署（Docker）

DeepSeek 做 LLM，SiliconFlow 做 embedding + reranker 的单容器部署。

| 组件 | Provider | 模型 / 端点 |
|---|---|---|
| LLM（事实抽取、reflect 等） | DeepSeek 直连 | `deepseek-v4-flash` @ `https://api.deepseek.com` |
| Embedding | SiliconFlow（OpenAI 兼容端点） | `Qwen/Qwen3-Embedding-4B`，**1536 维**（MRL 降维） |
| Reranker | SiliconFlow（原生 provider） | `Qwen/Qwen3-Reranker-4B` @ `https://api.siliconflow.cn/v1` |
| 数据库 | 容器内嵌入式 PostgreSQL（pg0） | pgvector，HNSW 索引 |
| 镜像 | `ghcr.io/vectorize-io/hindsight:latest-slim` | ~500 MB，不含本地模型 |

> 为什么用 slim：embedding/reranker 全部外置，不需要 full 镜像（~9 GB）里打包的本地模型。
> 为什么 DeepSeek 不能顺便做 embedding：DeepSeek 不提供 embeddings 端点，所以 embedding 走 SiliconFlow。

## 文件说明

| 文件 | 作用 |
|---|---|
| `docker-compose.yaml` | 服务定义：镜像、端口、环境变量、数据卷 |
| `.env` | API key（`DEEPSEEK_API_KEY`、`SILICONFLOW_API_KEY`），compose 自动注入，不要提交到任何仓库 |
| `sdk_smoke_test.py` | SDK 连通性冒烟测试（recall `default` bank，只读） |
| `agent_integration_example.py` | **集成示例 1**：三段式记忆循环的最小可运行 agent（见下文） |
| `reflect_demo.py` | **集成示例 2**：reflect 四幕能力演示（见下文） |
| `production_agent_demo.py` | **集成示例 3**：生产级异步写入、覆盖更新、标签隔离、精细检索与 MCP 探测 |
| `advanced_knowledge_demo.py` | **集成示例 4**：高阶能力——Mental Models、Pages、Knowledge Banks 融合与文件摄入 |

## 常用命令

```powershell
cd hindsight-deploy

docker compose up -d      # 启动（首次会拉镜像，几分钟）
docker compose ps         # 查看状态
docker compose logs -f    # 跟踪日志（Ctrl+C 退出，不影响容器）
docker compose down       # 停止并移除容器（数据保留在卷里）
docker compose down -v    # ⚠️ 停止并清空全部记忆数据
docker compose pull; docker compose up -d   # 升级到最新镜像
```

## 访问入口

- **Control Plane（Web 管理界面）**：http://localhost:9999
- **API**：http://localhost:8888（OpenAPI 文档在 `/docs`）

常用 API（bank 以 `default` 为例，首次使用需先建 bank）：

```
PUT  /v1/default/banks/default                 # 创建 bank（body 传 {} 即可）
POST /v1/default/banks/default/memories        # retain，body: {"items":[{"content":"..."}]}
POST /v1/default/banks/default/memories/recall # recall，body: {"query":"..."}
```

## Python Agent 集成

官方 SDK 是 `hindsight-client`（pip 安装），指向本部署的 `http://localhost:8888` 即可。目录里有两个已实测跑通的示例：

```bash
pip install hindsight-client        # 两个示例的共同依赖
```

### 示例 1：`agent_integration_example.py` —— 三段式记忆循环

**这是把 Hindsight 接入你自己 agent 的标准模式**（无论你的 agent 用什么框架）：

```
用户消息进来
  ① recall  —— 按消息召回相关记忆，注入 system prompt
  ② LLM     —— 调你的模型生成回答（示例里是 DeepSeek）
  ③ retain  —— 把本轮对话写回；事实抽取/实体链接/去重合并
               全部由 Hindsight 服务端完成，客户端零预处理
```

核心代码：

```python
from hindsight_client import Hindsight

memory = Hindsight(base_url="http://localhost:8888")

def chat(user_msg: str) -> str:
    # ① 回答前：召回相关记忆
    recalled = memory.recall(bank_id="my-agent", query=user_msg, max_tokens=2048)
    memory_block = "\n".join(f"- {r.text}" for r in recalled.results)

    # ② 调 LLM（示例用 DeepSeek，key 从环境变量读）
    answer = call_your_llm(system=f"...系统提示 + 长期记忆:\n{memory_block}", user=user_msg)

    # ③ 回答后：写回本轮对话
    memory.retain(bank_id="my-agent", content=f"用户: {user_msg}\n助手: {answer}")
    return answer
```

运行（需要 `DEEPSEEK_API_KEY`，示例从 `.env` 同名变量读取）：

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."     # 或自行 load .env
uv run --no-project --with hindsight-client --with openai python agent_integration_example.py
```

**实测结果**：第一轮告诉它"我叫张伟，住在杭州，最喜欢 Rust"；第二轮问"我最喜欢的编程语言是什么"，正确回答 **Rust**——跨轮次记忆生效。

生产接入要点：

| 要点 | 说明 |
|---|---|
| bank 隔离 | 一个用户/agent 一个 bank（`bank_id=f"user-{uid}"`），数据严格不互通 |
| `recall(max_tokens=...)` | 控制注入 prompt 的记忆体量，防止撑爆上下文 |
| `retain(retain_async=True)` | 后台处理模式，对话路径不被服务端 LLM 抽取阻塞（高吞吐用） |
| `retain(metadata={...})` | 来源标记，控制面 UI 可筛选 |
| 异步代码 | 全部方法有 `a` 前缀异步版：`await client.aretain(...)` / `arecall` / `areflect`，退出时调用 `await client.aclose()` |
| MCP | 服务器原生暴露 MCP 端点（`get_version().features.mcp` 已验证为 True），MCP 化的 agent 可直连 |

### 示例 2：`reflect_demo.py` —— reflect 四幕演示

recall 只给素材（记忆列表，无 LLM 调用）；**reflect 是服务端的"带人格推理"**：内部先检索，再按 Mental Models → Observations → Raw Facts 的优先级合并知识源，应用 bank 配置后用 LLM 生成一段综合回答（走 DeepSeek 计费）。

| | recall | reflect |
|---|---|---|
| 返回 | 记忆条目列表 | 综合文本（或结构化 JSON） |
| 服务端 LLM 调用 | 无 | 有一次 |
| 受 bank 人格配置影响 | 否 | 是（mission / directives / disposition 仅作用于 reflect） |

四幕各自展示的能力：

1. **基础 reflect**：三条零散事实 → 一段带出处的简介，主动声明"没有的信息"（职业/年龄），不幻觉
2. **`context` 参数**：同一问题「张伟适合做什么分享？」，技术分享背景 → 推荐 Rust/PKM 方向；HR 摸底背景 → 明确回答"无稳定性数据，无法判断"
3. **人格三件套**：自建高怀疑度（skepticism=5）bank + directive 硬规则，面对"朋友说公司明年上市估值翻十倍"的记忆——拒绝下判断、逐条拆解传言不可信的理由，**结尾逐字执行了 directive 要求的风险提示**
4. **结构化输出 + 证据溯源**：`response_schema` 直接返回 JSON（`{'name': '张伟', 'city': '杭州', 'favorite_language': 'Rust', 'confidence': 'high'}`）；`include_facts=True` 返回 `based_on`——回答依据的记忆 ID 和引文，可审计

运行（只读 `default` bank，自建自删 `reflect-demo` bank，结束后自动清理）：

```powershell
uv run --no-project --with hindsight-client python reflect_demo.py
```

**选型建议**：agent 主循环用 **recall 注入**（prompt 完全可控、省一次 LLM 调用）；**reflect** 适合独立问答入口、需要人格/合规硬约束的场景、以及"记忆问答直接出结构化数据"（`response_schema`）的需求。

### 示例 3：`production_agent_demo.py` —— 生产级 Agent 集成五幕演示

聚焦线上 Agent 接入 Hindsight 最常用的工程能力，全程使用异步接口（`aretain` / `arecall` / `areflect` + `await client.aclose()`），自建并自动清理 `prod-agent-demo` bank：

1. **异步后台写入 + 幂等重试**：`aretain(..., retain_async=True, operation_id=str(uuid.uuid4()))` 非阻塞提交任务，通过 `client.operations.get_operation_status()` 轮询至 `completed`；网络重试传相同 `operation_id` 不会重复写入
2. **批量写入 + 按文档覆盖更新**：`aretain_batch()` 一次写入多篇文档，再用相同 `document_id` + `update_mode="replace"` 修订项目排期（Q3 → Q4），替换旧事实而不产生矛盾冗余
3. **标签隔离与规则作用域**：
   - 对比 `tags_match="any"`（包含未打标签记忆）与 `tags_match="any_strict"`（严格排除未打标签记忆）
   - `tag_groups` 布尔组合过滤（`project:alpha AND NOT scope:confidential`），在单 bank 内实现权限隔离
   - 按标签生效的 `directive`（`tags=["domain:finance"]`）：普通查询不触发，命中财务标签时强制输出合规提示
4. **精细检索控制**：组合 `types`、`include_entities=True`、`include_chunks=True`、`query_timestamp`、`temporal_window`、`min_scores` 与 `trace=True`，按时间窗口和分数阈值控噪并拿回实体/原文块/检索轨迹
5. **MCP 原生接入验证**：检查 `features.mcp`，直接向 `http://localhost:8888/mcp/{bank_id}/` 发送标准 `initialize` 探测，并输出可直接粘贴使用的 `claude mcp add` 命令

运行：

```powershell
uv run --no-project --with hindsight-client python production_agent_demo.py
```

### 示例 4：`advanced_knowledge_demo.py` —— 高阶记忆与知识能力四幕演示

展示 Hindsight 区别于普通向量 RAG 的特色高阶能力，自建并自动清理 `adv-knowledge-demo` bank 与 `adv-ops-kb-demo` 知识库：

1. **Mental Models（心智模型）**：`acreate_mental_model()` 将零散架构事实自动综合为高层认知，`asearch_mental_models()` 混合检索；写入新决策后调用 `arefresh_mental_model()` 刷新，并通过 `aget_mental_model_history()` 查看版本历史
2. **Pages（自动刷新的合成文档树）**：`acreate_page_folder()` + `acreate_page()` 构建目录与合成 Markdown 页面，`aget_page_tree()` 查看树结构，`aget_page()` 读取渲染后的文档，`asearch_pages()` 混合搜索
3. **Knowledge Banks（外部知识库融合）**：`acreate_knowledge_bank()` + `aingest_knowledge_texts()` 入库运维手册，通过 `aupdate_bank_config(DEMO_BANK, knowledge_banks=[DEMO_KB])` 挂载到记忆 bank，单次 `areflect()` 同时融合“团队架构记忆 + 外部运维手册”生成排查方案
4. **文件记忆摄入**：`aretain_files()` 上传本地 Markdown 复盘报告并附带 `files_metadata` 标签；通过轮询 `client.operations.list_operations(bank_id, status=...)` 等待父解析任务及子 `batch_retain` 任务全部落库后，按标签精准召回文件内容

运行：

```powershell
uv run --no-project --with hindsight-client python advanced_knowledge_demo.py
```

> 注：`uv run --no-project` 创建独立的临时环境只装所需包。若把本目录放进一个 uv workspace（如 hindsight 源码仓库）内使用，`--no-project` 必不可少，否则 uv 会尝试同步整个 workspace。

## Bank 人格配置：mission / disposition / directive 详解

三者合称 bank 的"人格配置"，**只在 reflect 时生效**（recall 返回裸记忆，完全不经过它们）。

### 1. Mission —— 身份（"我是谁"）

一段自然语言身份陈述，reflect 时注入 system prompt 的角色位置（有 mission 用 mission，没有用服务器默认角色）。

```python
mission="我是严谨的科技投资观察者，只依据已记录的信息谨慎判断……"
```

两个作用：

- **定位**：告诉 LLM 回答问题时站在什么立场、用什么口吻（研究助手？投资顾问？生活秘书？）
- **知识侧重**：告诉 reflect 检索和综合时优先哪类信息

前身叫 `background`（现 `reflect_mission`），改名本身就说明它只影响 reflect。

### 2. Disposition —— 性格（"我怎么解读信息"）

三个维度，各 1–5 分，默认全 3。**软影响**——塑造解读风格，不是硬约束。

| 维度 | 1 分 | 3 分 | 5 分 |
|---|---|---|---|
| **skepticism** 怀疑度 | 照单全收 | 平衡 | 批判性审查所有信息的准确性和隐藏动机 |
| **literalism** 字面度 | 很灵活，读言外之意、推断意图 | 平衡 | 极度按字面解读，死抠确切措辞和承诺 |
| **empathy** 共情度 | 只看事实数据，忽略情绪 | 平衡 | 高度重视他人的情绪状态和处境 |

例如 `{"skepticism": 5, "literalism": 4, "empathy": 2}` = **极度怀疑 + 偏字面解读 + 低共情**，一个"冷面审计员"人设。

实现细节（值得知道）：光给数字没用——弱模型会把 `skepticism=5` 当**元数据**忽略，回答得跟 1 分一样。所以 Hindsight 把每一档**翻译成完整行为指令**再注入 prompt，如 5 分怀疑度对应 "You are highly skeptical and critically examine all information for accuracy and hidden motives"。≥4 或 ≤2 的维度还会追加精简指令；全 3（默认）什么都不注入，prompt 保持干净。

### 3. Directive —— 法律（"我绝不能做什么"）

**硬约束**，必须遵守。注入位置紧跟反幻觉规则之后、prompt 最顶部，标题 `## DIRECTIVES (MANDATORY)`，格式 `**规则名**: 规则内容`。

每个 directive 带三个管理参数：

| 参数 | 作用 |
|---|---|
| `priority` | 高的先注入（排前面权重高） |
| `is_active` | 开关，不用删就能停用 |
| `tags` | **按标签生效**：无标签的永远生效；打了标签的只在请求的 `tags` 匹配时生效（如"涉金融话题才启用合规规则"）；强制全部生效用 `reflect(apply_all_directives=True)` |

典型用途：合规红线（"永不推荐具体股票"）、格式要求（"必须引用来源"、"结尾加免责声明"）。

### 三者关系

```
mission     身份层：我是谁、站在什么立场    （软，定义角色）
disposition 性格层：我如何解读拿到的信息    （软，定义风格）
directive   法则层：无论如何必须遵守什么    （硬，定义红线，prompt 顶部优先注入）
```

对应 `reflect_demo.py` 第 3 幕的输出：**skepticism=5** 是它开头就说"我无法给出判断"、逐条拆解传言的原因；**empathy=2** 让它全程冷冰冰只谈证据；**directive** 是结尾逐字出现风险提示的原因——那条不是模型"自觉"加的，是硬规则强制出来的。

### 配置方式

- 建 bank 时传：`create_bank(bank_id=..., retain_mission=..., reflect_mission=...)`
- 配置 disposition 与其他项：`update_bank_config(bank_id, disposition_skepticism=5, disposition_literalism=4, disposition_empathy=2)` / `PATCH /v1/default/banks/{bank_id}/config`
- 全局 env 兜底：`HINDSIGHT_API_DISPOSITION_SKEPTICISM` 等（按层级配置，会被单 bank 覆盖）

## 注意事项

### 1. 镜像标签是 `latest-slim`，不是 `slim`

文档里写的 slim 变体，实际标签是 `ghcr.io/vectorize-io/hindsight:latest-slim`。用 `:slim` 会报 `manifest unknown`。

### 2. Embedding 维度已锁定为 1536，换模型 = 清库重来

首次启动时数据库按 1536 维建了 HNSW 向量索引（pgvector HNSW 上限 2000 维，Qwen3-Embedding-4B 原生 2560 维，所以通过 MRL 降维到 1536）。**已存向量和模型绑定**：以后换 embedding 模型或改维度，新旧向量不在同一空间，必须 `docker compose down -v` 清库（或新建 bank）。

### 3. API key 必须显式分离

`HINDSIGHT_API_EMBEDDINGS_OPENAI_API_KEY` 没设时会回落到 `HINDSIGHT_API_LLM_API_KEY`——也就是拿 DeepSeek 的 key 打 SiliconFlow，直接 401。本部署已在 compose 中显式指定，保持现状即可。

### 4. Worker ID 固定为 `hindsight-local`

容器默认用 hostname（每次重启都变）作 worker 身份，宕机时处理中的任务会卡死。已通过 `HINDSIGHT_API_WORKER_ID` 固定，不要删这个变量。

### 5. 数据持久化

数据存在命名卷 `hindsight_pg_data`（映射容器内 `/home/hindsight/.pg0`）。`docker compose down` 不删数据；只有 `-v` 才删。容器以 UID 1000 运行，如改用宿主机目录挂载需 `chown 1000:1000`。

### 6. 端口占用

固定占用宿主机 8888（API）和 9999（控制面）。冲突的话改 compose 里 `ports` 映射的左侧。

### 7. 依赖的外部服务

启动即依赖 DeepSeek 和 SiliconFlow 的 API 可达性和余额。retain/recall 失败时先看 `docker compose logs -f` 里的 provider 报错，再查两个 key 的额度。

### 8. Slim 镜像启用 Knowledge Banks 需配置文本 Embedder

Knowledge Banks 默认使用本地 `torch` 多模态 embedder，而 `latest-slim` 镜像不含 `torch`。本部署已在 `docker-compose.yaml` 中配置 `HINDSIGHT_API_KB_EMBEDDINGS_PROVIDER: text`，直接复用记忆库的 SiliconFlow `Qwen/Qwen3-Embedding-4B`（1536 维）端点，无需额外密钥或模型。

## 部署验证记录

### 2026-12-29（升级至 `v1.4.1`）

- 拉取最新 `ghcr.io/vectorize-io/hindsight:latest-slim`，保留原数据卷完成 Alembic 自动迁移，`/health` 与控制面（9999）均正常
- 全套 5 个脚本验证通过：`sdk_smoke_test.py`、`agent_integration_example.py`、`reflect_demo.py`、`production_agent_demo.py`、`advanced_knowledge_demo.py`

### 2026-09-25（首次部署）

- 迁移完成，embedding 列从 384 → 1536 维，HNSW 索引重建成功
- retain 中文内容 → DeepSeek 抽取出 3 条事实（住杭州 / 喜欢 Rust / 2024 年开始用 Hindsight），实体识别正常
- recall "用户住在哪里？最喜欢的编程语言是什么？" → 命中 6 条，目标事实排前两位
- 全链路（DeepSeek + SiliconFlow embedding + reranker）验证通过
