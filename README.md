# 字幕质检字段预算

弦页无障碍字幕供应组的纯后端工作流。长视频抽检可用的渲染检测字段有限，先找对人工退修标签信息量高且重复性低的字段。给下一轮抽检调度交接保留字段、排序和被压掉的相关字段。

## 目录结构

```text
├── backend/                   构建 FastAPI 服务和后台计算进程
│   ├── migrations/            PostgreSQL 建表脚本：用户、数据集、任务、审核、退修单与档期
│   ├── scripts/               装载演示账号和样本数据
│   │   ├── seed_demo.py       创建演示用户并导入样本批次与退修单
│   │   └── schedule_demo.py   打印演示退修批次的选片结果
│   ├── tests/                 排班估计与选片的回归测试
│   ├── src/                   API 和后台任务共用的 Python 源码
│   │   ├── app.py             FastAPI 应用入口，挂载路由和中间件
│   │   ├── worker.py          后台进程入口，领取并执行队列中的计算任务
│   │   ├── domain/            字幕质检字段预算与压片排班的领域逻辑
│   │   │   ├── contract.py    定义观测字段、取值范围和计算参数
│   │   │   ├── algorithm.py   实现互信息与冗余约束
│   │   │   ├── survival.py    Kaplan-Meier 截尾工时估计与条件概率
│   │   │   ├── scheduling.py  单档期选片与期望代价比较
│   │   │   └── fixture.py     生成演示用的合成观测数据
│   │   ├── models/            读写 PostgreSQL 中的用户、数据集、任务和审计记录
│   │   ├── routes/            登录、数据集导入、任务、审核与排班接口
│   │   ├── schemas/           校验数据集和计算任务的请求字段
│   │   └── services/          处理数据导入、执行计算，并导出审核通过的结果
│   ├── Dockerfile             构建 API 和后台进程共用的镜像
│   └── requirements.txt       后端 Python 依赖
├── gateway/                   Nginx 入口配置，将 HTTP 请求转发至后端 API
└── docker-compose.yml         配置网关、API、后台进程、PostgreSQL 和 Redis
```

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18232/healthz
curl --fail http://127.0.0.1:18232/api/workflow
```

直接访问 API 使用端口 19232，通过网关使用 18232，PostgreSQL 映射至 17732。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `caption-audit-r3.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-caption-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/caption-audits` 定位 `caption-audit-r3.csv`。自有批次通过 `POST /api/caption-audits` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/caption-audits/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 互信息与冗余约束 指标 `top_information`。门槛为 ≥ 0.03，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18232/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-caption-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 压片档排班

机房只剩一个压片档时，用历次退修单估计在修甲片能否在开机前交稿，给出该排甲片还是乙片的选择及代价。

- `POST /api/scheduling/rework-orders` 导入退修单：`order_no`、`label`、`opened_at`、可选 `completed_at` 与 `actual_hours`。未完单不填 `completed_at`。
- `POST /api/scheduling/rework-orders/{order_no}/completion` 登记完工。晚到的完工按 `actual_hours`（缺省为 `completed_at - opened_at`）重估，并返回重估前后的完工事件数与中位时长。
- `POST /api/scheduling/plan` 以 `slot_start`、可选 `as_of`、`reel_a`、`reel_b` 与 `costs` 计算选片。甲片已等时长由 `opened_at` 与 `as_of` 得出，预测为条件概率 `P(T<=已等+距开机 | T>已等)`；结果写明选择、概率及区间、两片代价与 `reason`。
- `POST /api/scheduling/confirm` 由审核员确认档期。`slot_bookings` 以档期为主键，同一档期并发确认只有一个成功，另一请求返回 `409 slot_taken` 并带出已确认的片名。已确认的档期再复算也只照排。

概率来自 Kaplan-Meier：已交单按实际工时计为事件，未完单按 `as_of` 已观察时长计为截尾，两者都留在风险集。甲片自身在开机前仍是截尾记录，预测用 `S(已等+距开机)/S(已等)` 的条件比，只取已等之后的事件，不会用甲片自己的观察来预测它自己。`backend/tests/test_scheduling.py` 覆盖手算例、条件概率、晚到重估与并发约束；`python -m scripts.schedule_demo` 打印演示批次的排班结果。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `lead_ms` | -1500–1500 |
| `overlap_ratio` | 0–1 |
| `speech_rate` | 0–22 |
| `glyph_density` | 0–28 |
| `gap_ms` | 0–2500 |
| `needs_recut` | 0–1 |

调优字段为 `feature_budget`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
