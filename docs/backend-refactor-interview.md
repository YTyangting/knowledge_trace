# Knowledge Trace：全栈项目说明、运行流程与面试手册

> 本文以当前真实源码和本机验证结果为准。原始业务项目时间为 2023.12–2024.04，MySQL、Redis、Celery、Docker、并发控制和性能优化属于后续工程化重构。不要将本机测试结果表述为生产环境容量。

## 0. 新人先读：先把项目理解成两条执行链路

第一次接手这个项目，不要先钻进模型代码。先记住：**Django Web 负责快速响应，Celery Worker 负责后台慢计算，二者通过 Redis 传递任务，通过 MySQL 共享业务数据。**

### 0.1 普通请求链路

```text
浏览器 -> Nginx -> Django -> MySQL/Redis -> Django 返回页面或 JSON
```

登录、题库列表、单题判题和查询报告都走这条链路。Django 在一次 HTTP 请求内完成工作并立即返回。

### 0.2 最终交卷链路

```text
浏览器提交试卷
  -> Django 判题并把答题记录、测验记录、SubmissionJob 写入 MySQL
  -> Django 调用 run_submission_analysis.delay(job_id)
  -> Celery 把“任务名 + job_id”写进 Redis 队列
  -> Django 立即把 job_id 返回浏览器
  -> 独立的 Celery Worker 从 Redis 取走任务
  -> Worker 从 MySQL 读取答题历史，执行 DGrKT、推荐和报告生成
  -> Worker 把结果和 succeeded/failed 状态写回 MySQL
  -> 浏览器轮询 Django，读取该用户的任务状态
```

如果不使用 Celery，DGrKT 推理、推荐和报告都在 Gunicorn 的 HTTP Worker 中执行：用户一直看到加载状态，其他请求也会等待空闲 Worker。引入 Celery 后，Web 请求只负责“验参、落库、发任务”，慢计算搬到独立进程，因此交卷接口可以快速返回。

### 0.3 Celery 的五个词，在本项目中分别是什么

| Celery 概念 | 通俗解释 | 本项目对应内容 | 代码位置 |
|---|---|---|---|
| Task | 一段允许后台执行的 Python 函数 | `run_submission_analysis`，执行知识追踪、推荐和报告 | `app01/tasks.py` |
| Producer | 把任务放入队列的一方 | Django 在最终交卷后调用 `.delay(job_id)` | `api/views/problem.py` |
| Broker | 暂存并分发任务消息的队列 | Redis；消息只包含任务名和 Job ID | `knowledge_trace/settings.py` |
| Worker | 常驻监听队列并执行任务的独立进程 | Compose 中的 `worker` 服务，并发数默认 2 | `compose.yaml` |
| Result/Status | 任务执行到了哪一步、结果是什么 | MySQL 中的 `SubmissionJob` 是最终状态；Redis 缓存状态 1 小时 | `app01/models.py`、`app01/tasks.py` |

这里最容易混淆的是 Redis 和 MySQL：Redis Broker 负责“把任务交给 Worker”，但不负责永久保存学习结果；MySQL 才是任务状态、预测分数和报告的真值源。因此 Redis 重启或缓存过期后，状态接口仍可以从 MySQL 恢复。

### 0.4 Celery 从启动到执行的完整代码路径

1. Django 启动时，`knowledge_trace/__init__.py` 导入 Celery 应用。
2. `knowledge_trace/celery.py` 创建 `Celery('knowledge_trace')`，从 Django settings 读取所有 `CELERY_` 配置，再自动发现各应用的 `tasks.py`。
3. `app01/tasks.py` 使用 `@shared_task` 注册 `run_submission_analysis`。
4. `compose.yaml` 启动 `celery -A knowledge_trace worker --concurrency=2`，Worker 常驻监听 Redis。
5. 最终交卷事务提交后，Django 执行 `run_submission_analysis.delay(str(job_id))`；`.delay()` 不会在当前请求里运行函数，只会向 Redis 发送任务消息。
6. Worker 收到消息后，先用条件更新把 Job 从 `queued` 改为 `running`。只有更新成功的 Worker 才继续，避免重复投递导致重复分析。
7. Worker 调用 `run_final_analysis()`，读取最近答题序列，执行 DGrKT，写入掌握度、推荐题和报告。
8. 成功后写 `succeeded`；临时异常最多重试两次并指数退避，最终失败写 `failed`。
9. 浏览器通过 Django 的任务状态接口查询结果，不直接访问 Redis 或 Celery。

### 0.5 新人如何在本机跑起来

```bash
# 1. 启动全部服务
docker compose up -d --build

# 2. 确认五个服务：db、redis、web、worker、nginx
docker compose ps

# 3. 查看 Web 是否启动成功
docker compose logs -f web

# 4. 另开终端查看 Worker 是否连接 Redis、是否收到任务
docker compose logs -f worker

# 5. 浏览器访问统一入口
open http://127.0.0.1:8080/
```

调试异步任务时，优先看三处：浏览器响应里的 `analysis_job_id`、MySQL 的 `SubmissionJob.status`、Worker 日志中的 received/succeeded/failed。不要只盯着页面加载动画。

### 0.6 推荐阅读顺序

1. `compose.yaml`：先看项目由哪些进程组成。
2. `knowledge_trace/settings.py`：看 MySQL、Redis、Celery 如何连接。
3. `api/views/problem.py` 的最终交卷逻辑：看 Web 如何保存数据和发送任务。
4. `app01/tasks.py`：看 Worker 如何抢占、重试和写回状态。
5. `MathProblems/MathProblems/KTmodel.py`：最后再看模型加载和推理。
6. `templates/dl_index.html`：看前端如何轮询并展示任务结果。

## 1. 项目概述、技术栈与项目内容

### 1.1 项目概述

项目面向数学学习中“做完题后反馈慢、不同学生练习内容相同、教师难以持续观察知识点掌握变化”的问题，构建了一个覆盖学习、测验、诊断、推荐和报告的智能教育平台。

用户可以在题库中练习或参加智能测验，系统完成代码执行与结果判定后，将答题序列交给 DGrKT 知识追踪模型，预测下一阶段得分和五类知识点掌握度，再基于薄弱知识点生成个性化推荐题；单题错误还可以调用 Qwen 生成错因分析。最终通过 ECharts 把历史成绩、知识点掌握度和学习建议可视化，形成“答题—诊断—推荐—反馈”的完整闭环。

### 1.2 技术栈：为什么用、在哪里用

| 技术 | 它解决什么问题 | 项目中具体用在哪里 | 关键源码 |
|---|---|---|---|
| Python | 统一实现 Web 业务、任务调度、数据处理和模型推理 | Django API、Celery Task、PyTorch 推理均使用 Python | `api/`、`app01/`、`MathProblems/` |
| Django | 接收 HTTP 请求，完成认证、参数校验、事务、ORM 查询和 JSON 响应 | 登录注册、题库、判题、最终交卷、报告和任务状态接口 | `knowledge_trace/urls.py`、`api/views/`、`app01/views.py` |
| Vue | 在浏览器管理题库、答题、测验和任务中心的交互状态 | 模板中的 Vue 实例调用 Django API，提交答案并轮询 Job | `templates/dl_index.html` 等模板 |
| MySQL 8 | 永久保存业务数据，并用事务、索引和唯一约束保证并发正确性 | 用户、题目、答题记录、测验、知识点掌握度、推荐、报告、SubmissionJob | `app01/models.py`、`knowledge_trace/settings.py` |
| Redis | 提供低延迟缓存和 Celery 消息通道 | 题库公共元数据缓存、Session、Celery Broker/Result Backend、任务状态缓存 | `knowledge_trace/settings.py`、`api/views/problem.py` |
| Celery | 把耗时且允许稍后完成的计算移出 HTTP 请求 | 后台执行 DGrKT、推荐题和学习报告，负责超时、重试与并发 Worker | `knowledge_trace/celery.py`、`app01/tasks.py` |
| PyTorch | 加载并运行 DGrKT 神经网络 | 模型反序列化、张量计算、`eval()` 与 `inference_mode()` 推理 | `MathProblems/MathProblems/KTmodel.py` |
| DGrKT | 根据按时间排列的答题序列估计学生知识状态 | 输出预测得分和五类知识点掌握度，作为推荐与报告输入 | `MathProblems/MathProblems/KTmodel.py`、`api/views/problem.py` |
| Qwen | 把题目、参考答案和学生作答转换为自然语言反馈 | 生成错因解释和同类练习；无密钥时走本地规则 | `api/views/tongyiAPI.py` |
| Docker Compose | 固化运行环境，让数据库、队列、Web 和 Worker 一键启动 | 编排 MySQL、Redis、Django Web、Celery Worker、Nginx 五个服务 | `compose.yaml`、`Dockerfile` |
| Nginx/Gunicorn | Nginx 负责入口与静态资源，Gunicorn 负责运行多个 Django HTTP 进程 | 浏览器先访问 Nginx，动态请求转发给 Web 容器中的 Gunicorn | `docker/nginx/default.conf`、`compose.yaml` |
| Math23K | 提供数学应用题原始数据 | 按运算符和数字数量整理为五类题目并建立知识点关系 | 数据库题库及元数据修复命令 |

**LangChain 真实性说明：**旧简历写过 LangChain、Chain 和对话记忆，但当前仓库没有 LangChain 依赖或调用，Qwen 使用 DashScope SDK 直接请求，而且会话消息没有跨请求持久化。因此当前简历不把 LangChain 和“多轮记忆”写成已实现能力。若后续确实要恢复，应先落地 PromptTemplate、会话历史存储和可回归测试，再加入简历。

### 1.3 项目内容

1. **用户与权限**：支持注册、登录、退出和基于 Django Session 的身份状态；任务、答题记录、推荐和报告均按当前用户隔离。
2. **题库练习**：支持分页、搜索、难度与知识点展示，使用 ACE Editor 在线作答并由后端统一判题。
3. **智能测验**：根据最近答题序列计算知识点掌握度，从薄弱知识点优先抽取不同难度的题目，同时穿插优势知识点维持覆盖面。
4. **异步智能分析**：最终交卷先持久化结果并快速返回，Celery Worker 在后台执行 DGrKT 推理、推荐生成和报告写入。
5. **最近智能分析任务中心**：展示排队、执行、成功或失败状态、预测分数、提交时间和执行时间；支持手动刷新，只在有活跃任务时每 3 秒自动轮询。
6. **学习报告**：通过雷达图、折线图、饼图展示知识点掌握度、历史得分、正确率和个性化学习建议。
7. **错因分析**：配置 API Key 时调用 Qwen；未配置或外部服务异常时使用本地规则兜底，避免核心答题链路不可用。
8. **性能与并发治理**：消除推荐链路 N+1，增加 Redis 缓存、提交幂等、Worker CAS 抢占和数据库原子计数。

## 2. 整体运行流程框架

### 2.1 运行时架构

```mermaid
flowchart LR
    U[浏览器<br/>Vue + Element UI + ACE + ECharts]
    N[Nginx<br/>统一入口 / 静态与媒体资源]
    W[Django + Gunicorn<br/>业务 API / 事务 / 判题编排]
    M[(MySQL 8<br/>业务真值源)]
    R[(Redis<br/>缓存 / Session / Broker / 任务结果)]
    C[Celery Worker<br/>DGrKT / 推荐 / 报告]
    Q[Qwen API<br/>可选错因分析]

    U -->|HTTP :8080| N
    N -->|动态请求| W
    N -->|/static /media| U
    W <-->|读写业务数据| M
    W <-->|缓存与任务投递| R
    R -->|分发任务| C
    C -->|读取历史 / 写分析结果| M
    W -.->|配置密钥时调用| Q
```

### 2.2 一次完整学习闭环

```mermaid
sequenceDiagram
    participant U as 用户/浏览器
    participant N as Nginx
    participant D as Django Web
    participant M as MySQL
    participant R as Redis
    participant C as Celery Worker

    U->>N: 登录并进入题库
    N->>D: 转发动态请求
    D->>R: 查询题库元数据缓存
    alt 缓存未命中
        D->>M: 分页查询题目并批量预取知识点
        D->>R: 写入 300 秒缓存
    end
    D->>M: 批量查询当前用户答题状态
    D-->>U: 返回题目列表
    U->>D: 执行代码/提交答案
    D-->>U: 返回判题结果
    U->>D: 最终交卷 + Idempotency-Key
    D->>M: 同一事务写测验、答题记录、SubmissionJob
    D->>R: 投递后台分析任务
    D-->>U: 约 0.08 秒返回 job_id
    R->>C: 分发 job_id
    C->>M: CAS 抢占 queued 任务
    C->>M: 读取最近答题序列
    C->>C: DGrKT 推理 + 推荐 + 报告
    C->>M: 写入掌握度、推荐、报告和 succeeded 状态
    U->>D: 轮询当前用户任务状态
    D->>R: 优先读短期状态缓存
    D->>M: 缓存未命中时回源
    D-->>U: 返回预测分数、状态和执行时间
```

## 3. 每一步如何实现，以及它的作用

### 3.1 容器启动与请求入口

Docker Compose 启动五个服务：`db`、`redis`、`web`、`worker`、`nginx`。

1. MySQL 和 Redis 先通过健康检查。
2. Web 容器执行数据库迁移与 `collectstatic`，再由 Gunicorn 启动多个 HTTP Worker。
3. Celery Worker 等待 MySQL、Redis 可用后启动，专门承担耗时计算。
4. Nginx 等待 Web 健康后开放 `8080`，将动态请求反向代理到 Django，并直接提供 `/static/` 和 `/media/`。

作用是把入口层、Web 业务、后台计算和状态存储分开。Web Worker 不承担长时间模型推理，静态资源也不消耗 Django 进程。MySQL 与 Redis 使用命名卷，容器重建后数据仍然存在；媒体目录使用宿主机绑定挂载，使历史图片和新上传文件保持一致。

### 3.2 登录、Session 与用户数据隔离

Django 完成账号认证，Session 使用 Redis 加速并采用 `cached_db` 模式：常用 Session 从 Redis 获取，数据库仍保留持久副本。涉及答题记录、任务、推荐和报告的查询都以 `request.user` 为过滤条件，而不是相信前端传入的用户 ID。

这样既减少重复鉴权查询，又保证 Redis 丢失时可以回源数据库。用户隔离放在服务端查询条件中，可以避免前端篡改参数读取他人的分析任务。

### 3.3 题库列表：先分页，再批量关联，再合并用户状态

题库公共元数据包括题干、难度和知识点，所有用户看到的内容相同，适合缓存 300 秒。实现顺序是：

1. 根据搜索词、页码和页大小生成缓存 Key。
2. 缓存未命中时先完成分页，只处理当前页题目。
3. 使用 `prefetch_related` 一次批量取出题目与知识点关系。
4. 将不含用户隐私的公共题目元数据写入 Redis。
5. 再按当前页题目 ID 一次性查询当前用户的通过状态，构造成字典与元数据合并。

不能把所有用户的答题状态直接混入公共缓存，否则会出现串数据；也不应该先预取整张题库再分页，否则缓存和内存开销会随题库增长。

### 3.4 在线答题与错因分析

前端使用 ACE Editor 收集表达式或代码，Axios 将题目 ID、提交类型和答案发送给 Django。后端统一做参数校验、执行和结果判定：

- “执行代码”只返回本次运行结果，不落正式测验记录。
- “题目提交/测验提交”记录结果并更新题目统计。
- 最终交卷进入异步知识分析链路。

错因分析属于增强能力：有 `DASHSCOPE_API_KEY` 时调用 Qwen，根据题干、答案和执行结果生成解释；没有密钥或外部调用失败时返回本地规则分析。这样外部大模型不是核心交卷链路的单点故障。

### 3.5 智能测验如何抽题

系统不是简单随机抽题，而是先读取用户最近最多 70 条答题记录，并按时间恢复为正序序列。DGrKT 根据题目、知识点、难度和答题结果推断五类知识点的掌握概率，然后把知识点分为相对薄弱与相对优势两组：

1. 薄弱知识点优先选择简单、中等题，降低连续失败带来的挫败感。
2. 改进阶段加入中等、困难题，逐步提高挑战。
3. 优势知识点穿插少量题目，避免测验只覆盖短板。
4. 候选题 ID 先批量查询，去重后用 `in_bulk` 一次加载题目对象。
5. 推荐关系最后使用 `bulk_create` 批量写入。

如果用户历史不足 10 条，系统不会把不稳定预测包装成精确结论，而是提示继续积累练习数据。

### 3.6 最终交卷：事务、幂等和快速返回

浏览器最终交卷时携带 `Idempotency-Key`。服务端在一个 `transaction.atomic()` 中完成：

1. 根据 `(user, idempotency_key)` 创建或读取 `SubmissionJob`。
2. 写入 `TestRecord` 测验汇总。
3. 批量写入各题 `ProblemRecords`。
4. 通过 Django `F` 表达式原子增加题目提交数和通过数。
5. 将 Job 关联到本次测验并提交事务。

数据库唯一约束是并发情况下的最终防线。相同幂等键再次到达时直接返回已有 Job，不重复生成答题记录。事务提交成功后才调用 `run_submission_analysis.delay(job_id)`，因此 Worker 不会读到尚未提交的数据。正常情况下 HTTP 只完成校验、持久化和任务投递，约 0.08 秒即可返回。

若 Redis/Celery Broker 临时不可用，业务答题数据已经提交；Web 会把任务切换为同步分析，以可用性优先，避免“交卷成功但结果丢失”。

### 3.7 Celery 任务：状态机、CAS 抢占、超时与重试

`SubmissionJob` 状态机为：

```text
queued -> running -> succeeded
                  -> failed
```

Worker 不是先读取状态再修改，而是执行类似 `UPDATE ... WHERE status='queued'` 的条件更新。只有影响行数为 1 的 Worker 抢占成功，这就是 Compare-And-Set。即使 Broker 重复投递，第二个 Worker 也无法把同一 Job 再次改为 `running`。

任务设置 110 秒软超时、120 秒硬超时、最多两次重试，并使用指数退避。成功时写入预测分数、推荐和报告；异常时记录用户可理解的失败状态，任务列表接口不会把底层堆栈或敏感异常直接返回前端。

### 3.8 DGrKT 推理与模型缓存

Worker 根据用户最近答题记录构造时序特征，再生成用于预测的候选序列。模型使用 `lru_cache(maxsize=1)` 在每个 Worker 进程内只加载一次，设置 `model.eval()` 并在 `torch.inference_mode()` 中推理：

- `eval()` 关闭 Dropout 等训练行为，使推理稳定。
- `inference_mode()` 不构建梯度图，降低 CPU/内存开销。
- 进程内缓存避免每个任务重复从磁盘加载模型。

需要说明边界：Celery 多进程之间不共享 Python 内存，所以每个 Worker 进程仍会各有一份模型。若模型变大，应降低 Worker 并发，或将模型拆成独立推理服务并支持批处理。

### 3.9 推荐链路的 N+1 优化

旧逻辑先查询一批记录，再在循环中逐条访问题目、知识点和用户关系。第一次列表查询是“1”，随后每条记录触发的附加查询是“N”；如果循环里还有多对多嵌套，就会接近 `1 + N + N×M`。专项基线因此出现 9,000+ 次 SQL 和 43.15 秒耗时。

优化方式：

- 多对一/一对一使用 `select_related`，通过 JOIN 一次取回。
- 多对多/反向关系使用 `prefetch_related`，以少量 SQL 批量取回并在内存拼装。
- 只取需要的 ID 使用 `values_list`，候选题使用 `in_bulk`。
- 推荐关系使用 `bulk_create`，避免逐条 `save()`。
- 稳定公共元数据使用 Redis；用户状态始终按用户实时查库。
- 使用 `CaptureQueriesContext` 同时统计耗时和 SQL 数，防止缓存掩盖 ORM 问题。

专项验证从 43.15 秒、9,000+ SQL 降至 0.14 秒、19 SQL。这个结果主要来自查询计划和批量化，Redis 是第二层优化，而不是 N+1 的根本解决方案。

### 3.10 学习报告与任务中心

Worker 将知识点掌握度、预测得分和建议写入 MySQL。前端用 ECharts 将五类掌握度绘制为雷达图，将历史成绩绘制为折线图，并用饼图展示正确率。

单次交卷页面按 Job ID 查询状态；首页任务中心查询当前用户最近任务，展示提交状态、预测分数、提交时间和执行时间。任务中心支持手动刷新，并只在存在 `queued/running` 任务时每 3 秒自动轮询，任务全部结束后停止定时器，减少无意义请求。

MySQL 保存最终状态，Redis 只缓存短期状态。Redis 重启或 Key 过期不会丢失结果，API 可回源数据库。

## 4. 为什么选择这些技术

| 技术选择 | 选择原因 | 没有选择或需要权衡的方案 |
|---|---|---|
| MySQL 8 | 支持事务、行级锁、唯一约束、索引和多连接并发，适合 Web + Worker 共同写入 | SQLite 更适合单机原型，写并发与容器化运维能力有限 |
| Redis | 同时满足低延迟缓存、Session 和 Celery Broker；项目规模下部署成本低 | 不能把它当业务真值源，缓存失效和重启必须可回源 |
| Celery | 与 Django 集成成熟，具备重试、超时、并发 Worker 和任务状态能力，正好匹配“执行一次分析任务” | 直接在 HTTP 中同步执行会占住 Gunicorn；自建线程池缺少持久队列和故障恢复 |
| 数据库轮询 | 状态变化频率低、实现简单、断线后自然恢复，3 秒对任务中心足够 | WebSocket/SSE 实时性更高，但需要连接管理；当前收益不抵复杂度 |
| Nginx + Gunicorn | Nginx 擅长静态资源与反向代理，Gunicorn 管理多个 Django Worker | Django `runserver` 仅用于开发，不适合作为部署服务器 |
| Docker Compose | 单机即可复现依赖、网络、卷和健康检查，适合作品演示和面试 | 当前不需要 Kubernetes 的调度和集群复杂度 |
| DGrKT | 使用答题序列建模知识状态，比只按总正确率推荐更能表达学习过程 | 预测质量仍依赖数据规模与训练质量，历史不足时不应过度解释 |
| Qwen + 本地兜底 | 大模型适合生成自然语言错因解释，本地规则保证核心链路可用 | 不将大模型输出作为判题真值，避免幻觉影响正式结果 |

## 5. 数据模型与并发正确性

### 5.1 关键实体

- `UserInfo`：账号与学习者身份。
- `Problems`、`Concepts`、`Problems2Concepts`：题目、知识点及多对多关系。
- `ProblemRecords`：用户每次答题结果，是知识追踪的时序输入。
- `TestRecord`：一次测验的题量、通过数、得分和时间。
- `Users2Concepts`：用户对各知识点的掌握度。
- `ProblemsRecommendation`：用户与推荐题关系。
- `SubmissionJob`：异步分析任务、幂等键、状态、结果及各阶段时间。

### 5.2 幂等的三层防线

1. 前端网络重试复用同一个 `Idempotency-Key`。
2. 数据库使用 `(user, idempotency_key)` 唯一约束，防止两个并发请求同时创建。
3. Worker 使用 `queued -> running` 条件更新，防止同一任务被重复执行。

题目计数采用数据库 `F()` 原子自增，避免两个请求都读取旧值后相互覆盖。这里解决的是“重复请求、重复投递和丢失更新”三类不同问题，不能只用一个前端按钮禁用来代替。

## 6. 代码定位

| 能力 | 主要源码 |
|---|---|
| 数据库、Redis、Celery 配置 | `knowledge_trace/settings.py` |
| 五服务部署 | `compose.yaml`、`Dockerfile`、`docker/nginx/default.conf` |
| 题库分页、缓存与关联预取 | `api/views/problem.py` |
| 最终交卷、事务与幂等 | `api/views/problem.py` |
| 异步任务状态机与重试 | `app01/tasks.py` |
| `SubmissionJob` 与唯一约束 | `app01/models.py`、`app01/migrations/0029_submissionjob_outboxevent.py` |
| DGrKT 模型缓存与推理 | `MathProblems/MathProblems/KTmodel.py` |
| 推荐批量查询与写入 | `api/views/problem.py`、`app01/views.py` |
| Qwen 错因分析及本地兜底 | `api/views/tongyiAPI.py` |
| 任务中心和轮询交互 | `templates/dl_index.html` |
| 业务与性能回归 | `scripts/business_smoke.py`、`scripts/business_flow_test.py`、`scripts/performance_smoke.py` |

## 7. 面试回答

### 7.1 60 秒项目介绍

这个项目是一个基于 Django 和 Vue 的智能数学学习平台，核心目标是把题库练习、知识诊断、个性化推荐和学习报告串成闭环。用户提交测验后，系统用 DGrKT 根据历史答题序列预测五类知识点掌握度和下一阶段得分，再生成薄弱项推荐题；单题错因可由 Qwen 解释，报告通过 ECharts 可视化。工程上我把 SQLite 迁移到 MySQL，用 Redis 做缓存、Session 和 Celery Broker，把模型推理、推荐和报告从 HTTP 请求拆成异步 Job。推荐链路通过关联预取、批量查询和批量写入消除 N+1，专项耗时从 43.15 秒降到 0.14 秒，SQL 从 9,000 多次降到 19 次；交卷接口约 0.08 秒返回。并发方面使用幂等键唯一约束、CAS 任务抢占和数据库原子计数，最后通过 Docker Compose 编排 Nginx、Web、Worker、MySQL 和 Redis 五个服务。

### 7.2 3 分钟展开回答

我主要从业务闭环和工程改造两部分介绍。

业务上，前端使用 Vue、Element UI、ACE Editor 和 ECharts，完成题库分页、在线答题、智能测验、错因分析、任务中心和学习报告。后端用 Django 提供 JSON API，MySQL 保存题目、知识点、答题时序、测验结果和用户掌握度。最终交卷后，DGrKT 根据最近最多 70 条答题记录推断五类知识点掌握度，推荐模块优先从薄弱知识点选择简单和中等题，再加入提升题与优势知识点题目，形成个性化练习。

工程上，第一个问题是性能。旧推荐逻辑在循环中反复查题目与知识点，形成嵌套 N+1。我把外键改为 `select_related`，多对多改为 `prefetch_related`，候选题用 `values_list + in_bulk` 一次装载，推荐关系用 `bulk_create`，再把公共题目元数据放到 Redis。专项测试由 43.15 秒、9,000+ SQL 优化到 0.14 秒、19 SQL。

第二个问题是交卷等待。DGrKT 推理和报告生成属于 CPU 密集且耗时不稳定的工作，如果放在 Gunicorn 请求中会占用 HTTP Worker。我用 Celery + Redis 把它拆成 `SubmissionJob`：Web 在事务里保存答题和任务后立即返回 Job ID，Worker 后台处理，前端展示状态并轮询。模型通过进程内缓存和 `inference_mode` 降低重复加载与梯度开销。

第三个问题是并发正确性。交卷使用 `Idempotency-Key` 和数据库唯一约束，重复请求返回原 Job；Worker 用条件更新从 `queued` 抢占到 `running`，避免重复执行；统计计数用 `F` 表达式原子自增。最后用 Docker Compose 把五个服务和持久卷编排起来，由 Nginx 统一入口。我的重点不是堆技术名词，而是给每个真实问题匹配相应的工程方案，并通过业务回归、SQL 数和响应时间验证结果。

## 8. 高频追问与参考回答

### Q1：什么是 N+1？这个项目里具体指什么？

先查出 N 条推荐或答题记录需要 1 次 SQL，然后循环访问每条记录的题目、知识点或用户状态，又执行 N 次甚至 N×M 次 SQL。项目旧推荐链路就是在循环中反复读取题目—知识点关系，最终超过 9,000 次 SQL。解决顺序是先用 `select_related/prefetch_related` 和批量查询把查询数降到常数级，再用 Redis 减少重复读；只加缓存不能从根本上解决缓存未命中时的 N+1。

### Q2：为什么从 SQLite 换成 MySQL？

SQLite 适合本地原型，但 Web 和多个 Celery Worker 会并发读写，MySQL 的行级锁、事务、唯一约束、连接管理和索引能力更合适。迁移数据库本身不会自动解决慢查询，仍需要优化 ORM 查询计划和索引。

### Q3：Redis 在项目里到底有几种作用？

四类：公共题库元数据缓存、Django `cached_db` Session、Celery Broker/Result Backend、短期 Job 状态缓存。它们的一致性要求不同。业务结果始终写 MySQL，Redis 丢失时可以回源；用户私有状态不进入共享题库缓存。

### Q4：为什么要 Celery，不直接开线程？

线程仍依附于 Web 进程，进程重启任务会丢，而且缺少持久队列、跨进程并发、超时、重试和统一状态。Celery 将任务与 HTTP 生命周期解耦，Redis 保存待执行消息，Worker 可独立扩缩容，且能通过 Job 状态对用户可见。

### Q5：异步化后为什么接口 0.08 秒，但任务还要更久？

0.08 秒是 Web 完成判题数据持久化和任务投递的响应时间，并不是模型计算时间。DGrKT 热模型分析约 0.67 秒，冷启动首次加载约 2.59 秒。异步化改善的是用户等待和 HTTP Worker 占用，不会消除计算本身。

### Q6：如何保证重复点击不会生成两份数据？

前端在同一次提交和网络重试中复用幂等键；后端用 `(user, idempotency_key)` 唯一约束兜底。重复请求查询到已有 Job 就直接返回。仅靠前端禁用按钮挡不住超时重试、双端请求或并发到达。

### Q7：CAS 抢占解决了什么？

消息队列可能重复投递，多个 Worker 也可能同时拿到同一 Job。条件更新只允许 `status='queued'` 的行变为 `running`，数据库返回影响行数。只有一个 Worker 成功，其他 Worker 直接结束，避免重复推理和重复推荐。

### Q8：任务执行一半 Worker 崩溃怎么办？

当前有软/硬超时和最多两次重试，业务写入由事务保护，重复执行还有 Job 抢占约束。进一步生产化会开启更严格的 late ack、设置 visibility timeout，并增加对长期 `running` Job 的定时回收与告警。面试中不能把当前实现夸成完整分布式容错。

### Q9：为什么用轮询而不是 WebSocket？

分析状态只有几个阶段，变化频率低。3 秒轮询简单、断线恢复自然、无需维护长连接；任务结束后停止轮询，开销可控。如果未来需要逐 Token 或秒级进度，可改 SSE 或 WebSocket，后端仍复用现有 Job 状态机。

### Q10：Redis 缓存如何保证一致性？

MySQL 是真值源，缓存只保存读多写少的公共元数据，TTL 为 300 秒。题库发生写操作时应主动删除对应 Key，TTL 负责兜底。用户答题状态实时查库，不与公共缓存混合。更高并发时可加入随机 TTL、互斥重建或逻辑过期。

### Q11：为什么模型用 `lru_cache`？有什么问题？

它让同一个 Worker 进程只加载一次模型，显著降低后续任务延迟；配合 `eval` 和 `inference_mode` 减少推理开销。缺点是多个 Celery 进程仍各持有一份模型，内存随并发数增长。模型更大时应降低进程数，或拆成独立推理服务。

### Q12：Qwen 会不会影响判题正确性？

不会。代码执行与结果判定由确定性后端逻辑完成，Qwen 只负责生成解释和练习建议，不是最终裁判；调用失败时还有本地规则兜底。因此大模型幻觉不会改变正式得分。

### Q13：Docker 卷有什么作用？

MySQL 和 Redis 使用命名卷，把数据生命周期与容器生命周期分开；删除或重建容器不会自动删除卷。静态文件使用共享卷，媒体文件绑定宿主机目录，使 Web 上传后 Nginx 能立即访问。不要执行 `docker compose down -v`，除非明确要清空所有持久数据。

### Q14：项目真正体现全栈的地方是什么？

不是简单同时写了前后端，而是从 Vue 交互、ACE 提交、Django API、MySQL 数据建模、Redis 缓存、Celery 后台任务、DGrKT/Qwen 智能能力、ECharts 报告，到 Nginx 与 Docker 部署形成可运行闭环；同时能解释数据如何流动、异常如何降级、用户如何看到任务状态。

### Q15：下一步你会如何优化？

优先补可观测性和容量验证：增加结构化日志、任务耗时与失败率指标、慢 SQL 监控和链路追踪；使用 k6/Locust 验证不同 Web Worker 与 Celery 并发配置；为长期任务增加回收机制；为题库编辑补主动缓存失效。只有出现独立团队、独立伸缩或多消费者需求时，才考虑进一步拆服务。

## 9. 已验证指标与表述边界

### 9.1 已验证结果

- 推荐生成专项基准：43.15 秒 / 9,000+ SQL → 0.14 秒 / 19 SQL。
- 最终交卷接口：本机多次验证约 0.04–0.08 秒返回异步 Job，简历采用更保守的约 0.08 秒。
- DGrKT 分析：热模型约 0.67 秒，冷启动约 2.59 秒。
- 2026-10-20 本机 Docker 性能冒烟：题库列表冷缓存 0.024 秒 / 3 SQL，热缓存 0.007 秒 / 3 SQL；薄弱项测验 0.042 秒 / 13 SQL；报告 0.087 秒 / 34 SQL；题目详情 0.004 秒 / 5 SQL。

这些指标来自不同链路和本机环境，不能据此推导未测试的 QPS，也不能把题库列表耗时与推荐生成耗时混为一项。

### 9.2 可以说与不能说

可以说：

- 完成 SQLite 到 MySQL 的历史数据迁移。
- 消除关键推荐链路 N+1，并用 SQL 数量和耗时做回归验证。
- 实现可重试异步任务、用户隔离的任务中心、提交幂等和 CAS 抢占。
- 完成五服务容器化部署和核心业务闭环验证。

不能说：

- 生产级高可用、百万并发、线上零故障。
- 已经完成 Kubernetes 集群或真实大规模压测。
- DGrKT 或 Qwen 的预测绝对正确。

## 10. 现场演示与验证命令

```bash
cd /Users/mkting/Desktop/code/kt/knowledge_trace
docker compose ps
docker compose exec -T web python manage.py check
docker compose exec -T web python scripts/performance_smoke.py
docker compose exec -T web python scripts/business_smoke.py
docker compose exec -T web python scripts/business_flow_test.py
```

面试演示建议按“进入题库—提交测验—立即看到 Job—任务中心刷新—打开报告—查看推荐题”的顺序，最后再展示 `performance_smoke.py` 的 SQL 数与耗时，避免只讲组件而没有业务结果。
