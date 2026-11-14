# Knowledge Trace

基于 Django、Vue、MySQL、Redis、Celery 与 DGrKT 的智能教育平台。系统覆盖登录注册、题库练习、ACE 在线答题、智能测验、知识追踪、个性化推荐、Qwen 错因分析和 ECharts 学习报告，并通过 Docker Compose 提供可复现的五服务部署。

第一次接触 Django/Celery 时，请先阅读 [`docs/backend-refactor-interview.md`](docs/backend-refactor-interview.md) 的“新人先读”部分：它从同步请求与异步任务两条链路出发，逐步解释每项技术的作用、代码位置、Celery 消息如何流转以及本地调试方法。

## 当前架构

```text
Browser
   |
   v
Nginx :8080 ---> Django + Gunicorn ---> MySQL 8
                      |
                      v
                    Redis ---> Celery Worker ---> DGrKT / 推荐 / 报告
```

- **Nginx**：统一入口、反向代理，并直接提供静态文件和媒体资源。
- **Django + Gunicorn**：处理认证、题库、判题、测验、报告与任务状态 API。
- **MySQL 8**：保存用户、题库、答题记录、测验、知识点掌握度、推荐题和异步任务，是业务真值源。
- **Redis**：用于题库元数据缓存、`cached_db` Session、Celery Broker/Result Backend 和短期任务状态缓存。
- **Celery Worker**：异步执行 DGrKT 推理、推荐题生成和学习报告计算，避免长期占用 HTTP Worker。

## Docker Compose 一键启动

```bash
cd /Users/mkting/Desktop/code/kt/knowledge_trace
cp .env.example .env
docker compose up -d --build --remove-orphans
```

默认地址：

- Nginx 入口：`http://127.0.0.1:8080/`
- Django 直连：`http://127.0.0.1:8001/`
- MySQL：`127.0.0.1:3306`
- Redis：`127.0.0.1:6379`

MySQL 使用 `kt_mysql_data` 卷，Redis 使用 `kt_redis_data` 卷；重建容器不会删除业务数据。仓库中的 `media/` 同时挂载给 Web、Worker 与 Nginx，历史文章图片和新上传文件使用同一份数据。

首次迁移历史 SQL 备份时，先只启动 MySQL：

```bash
docker compose up -d db
docker compose cp knowledge_trace.sql db:/tmp/knowledge_trace.sql
docker compose exec -T db sh -c \
  'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE" < /tmp/knowledge_trace.sql'
docker compose run --rm web python manage.py migrate
docker compose run --rm web python manage.py repair_math_problem_metadata
```

后续启动不要重复导入 SQL。`db.sqlite3` 只是历史文件，当前配置不会读取它。

## 本地开发

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d db redis
python manage.py migrate

REDIS_URL=redis://127.0.0.1:6379/0 \
KT_ASYNC_ANALYSIS=true \
python manage.py runserver 127.0.0.1:8001

REDIS_URL=redis://127.0.0.1:6379/0 \
KT_ASYNC_ANALYSIS=true \
celery -A knowledge_trace worker --loglevel=INFO --pool=solo
```

未配置 Redis 时，页面缓存回退到 Django 进程内缓存；`KT_ASYNC_ANALYSIS=false` 时，知识分析回退为同步执行。即使 Broker 临时不可用，答题结果也会先提交到 MySQL，再由 Web 端切换同步分析，不会丢失已经完成的交卷。

## 提交与异步分析

最终交卷调用 `POST /api/aceProblemExecute/`。接口在同一个 MySQL 事务中写入答题记录和 `SubmissionJob`，事务提交后再投递 Celery，并立即返回 `analysis_job_id`。任务状态为：

```text
queued -> running -> succeeded | failed
```

答题页按 Job ID 查询单个任务；首页“最近智能分析”任务中心只在存在活跃任务时每 3 秒刷新一次。两个接口都按当前登录用户过滤，避免跨用户读取任务和分析结果。

## 业务与性能验证

```bash
python scripts/business_smoke.py
python scripts/business_flow_test.py
python scripts/performance_smoke.py
```

- `business_smoke.py`：验证主要页面和接口可访问。
- `business_flow_test.py`：使用临时账号执行注册、题库提交、测验、异步分析、报告和推荐的完整闭环，最后清理测试数据。
- `performance_smoke.py`：输出典型接口耗时和 SQL 数量，用于防止 N+1 查询回归。

## 常用环境变量

- `KT_DB_NAME` / `KT_DB_USER` / `KT_DB_PASSWORD` / `KT_DB_HOST` / `KT_DB_PORT`
- `REDIS_URL`
- `KT_ASYNC_ANALYSIS`
- `KT_CELERY_CONCURRENCY` / `KT_WEB_WORKERS`
- `DJANGO_SECRET_KEY`
- `DASHSCOPE_API_KEY`（留空时智能错因分析使用本地规则兜底）
