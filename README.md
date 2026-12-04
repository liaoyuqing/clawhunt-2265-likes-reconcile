# 会员动态点赞接口（幂等切换、计数对账与频率限制）

订单 2265 的交付工程：FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16 + Redis。
提供动态点赞 / 取消点赞两个幂等接口、同事务计数的数据库约束、Redis 频率限制、每日对账脚本，以及可复跑的单元与并发测试。

## 1. 依赖与运行环境

| 组件 | 版本要求 | 说明 |
| --- | --- | --- |
| Python | 3.11+ | 本工程在 3.11.9 上实测 |
| PostgreSQL | 16.x | 需要 `gen_random_uuid()`（PG13+ 内置）与 `GREATEST` |
| Redis | 7.x | 频率限制用 ZSET + Lua 脚本 |
| 依赖包 | 见 `requirements.txt` | fastapi、uvicorn、SQLAlchemy 2、alembic、psycopg 3、redis、pytest、httpx |

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows；Linux/macOS 用 source .venv/bin/activate
pip install -r requirements.txt
```

本工程不依赖任何第三方云 SDK，不向境外发送数据；除 PostgreSQL 与 Redis 外无外部依赖。

## 2. 配置

配置全部从环境变量读取，缺失必填项时启动即抛错，不在代码或仓库中保存连接串与口令。

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `DATABASE_URL` | 是 | 无 | SQLAlchemy 连接串，格式 `postgresql+psycopg://$PGUSER:$PGPASSWORD@$PGHOST:$PGPORT/$PGDATABASE` |
| `REDIS_URL` | 是 | 无 | Redis 连接串，格式 `redis://:$REDIS_PASSWORD@$REDIS_HOST:$REDIS_PORT/5` |
| `RATE_LIMIT_PER_MINUTE` | 否 | 30 | 每位会员 60 秒窗口内的操作上限 |
| `RATE_LIMIT_PREFIX` | 否 | `ch2265:like` | Redis 键前缀，便于多环境隔离 |
| `RATE_LIMIT_FAIL_OPEN` | 否 | `1` | Redis 不可用时是否放行（`0` 表示拒绝） |
| `DB_POOL_SIZE` | 否 | 15 | 连接池大小；并发测试需要 ≥10 |

`cp .env.example .env` 后按运行环境填写；`.env` 已在 `.gitignore` 中，不会进入仓库。

## 3. 数据库迁移

```bash
python -m alembic upgrade head
```

两个版本：`0001_member_posts` 建动态表基线（动态发布工单维护，本单只读该表并维护 `like_count`）；`0002_member_post_likes` 建点赞表、唯一约束 `(post_id, member_id)`、有效行部分索引与外键。

## 4. 启动

```bash
uvicorn app.main:app --port 8000
```

健康检查：`GET /healthz`，数据库与 Redis 都正常时返回 `{"status":"ok",...}`，异常时返回 503。

## 5. 接口

### 5.1 点赞（幂等）

`PUT /api/mini/posts/{post_id}/like`

- 请求头：`X-Member-Id`（会员身份接口桩，见第 9 节）、`X-Site-Id`（可选站点过滤，带上时动态必须属于该站点）
- 返回 200：`{"liked": true, "like_count": 1}`；重复点赞仍为 200 且计数不变
- 动态不存在、已软删、状态不是 `published`、站点不符：404 `{"detail":"post not found"}`（不区分原因，不返回动态标题与作者）
- 窗口内超过 30 次：429 `{"detail":"rate limit exceeded"}`，附 `Retry-After` 与 `X-RateLimit-Reset`

### 5.2 取消点赞（幂等）

`DELETE /api/mini/posts/{post_id}/like`

- 返回 200：`{"liked": false, "like_count": 0}`；未点赞时取消同样 200 且计数不变
- 取消是单条带谓词 `UPDATE ... WHERE deleted_at IS NULL RETURNING id`：并发取消时只有真正翻转的那次拿到行并减计数，其余语句重新求值谓词后返回空，不会重复减

两个接口响应头都带 `X-RateLimit-Limit` / `X-RateLimit-Remaining` / `X-RateLimit-Reset`；Redis 不可用降级时额外带 `X-RateLimit-Degraded: 1`。

## 6. 实现要点

1. **一件事一行**：`member_post_likes` 的唯一约束落在 `(post_id, member_id)`，取消点赞是写 `deleted_at` 软删，重新点赞把 `deleted_at` 置回 NULL，全程只有一行，不存在「有效点赞 2 条」的中间态。
2. **并发只加一次**：点赞用 `INSERT ... ON CONFLICT (post_id, member_id) DO UPDATE SET deleted_at = NULL WHERE member_post_likes.deleted_at IS NOT NULL RETURNING id`，只有真正从「未点赞」变为「点赞」的请求能拿到返回行，也只有它执行 `UPDATE member_posts SET like_count = like_count + 1`。10 个并发请求里其余 9 个在冲突分支等待首个事务提交，`WHERE` 求值为假、不返回行，因此计数只加 1。
3. **同事务**：点赞记录与 `like_count` 的变更在同一个数据库事务内提交，失败一起回滚；对账脚本因此可以按记录重算。
- **频率限制**：Redis ZSET 记录每次操作时间戳，单个 Lua EVAL 原子地清理窗口外成员、计数、写入并续期，60 秒滑动窗口内第 31 次返回 429；并发请求不会各自读到旧计数再各自放行，30 是硬上限。相比按整分钟分桶的固定窗口，不会在分钟边界放行双倍请求。键带 `PEXPIRE`，不会出现永久计数。`X-RateLimit-Reset` 在放行与拒绝路径用同一算法：窗口内最早一条的分数 + 60 秒 - 当前时刻，向上取整到秒，表示「窗口何时重新有空位」，因此连续请求时它会递减，不是常数 60。
5. **点赞不触发订阅消息**：代码中没有任何消息推送调用，符合本单「避免打扰作者」的要求。

## 7. 每日对账脚本

```bash
python -m app.cli likes reconcile --site-id <site>            # 只打印差异，默认 dry-run
python -m app.cli likes reconcile --site-id <site> --apply    # 落库修正
```

脚本按 `member_post_likes WHERE deleted_at IS NULL` 分组重算每个动态的有效点赞数，与 `member_posts.like_count` 比对：逐条打印 `post <id> 旧值=… 新值=…`，`--apply` 时在同一事务内更新并输出末行 `修正 N 条`；dry-run 输出末行 `待修正 N 条（dry-run，加 --apply 落库）`。软删动态与其它站点不在处理范围。

## 8. 测试与证据

测试直接连真实 PostgreSQL 16 与真实 Redis（不使用 sqlite 或内存缓存替代），每个会话先由 Alembic 重建 schema。

```bash
pytest -q                        # 27 passed（需要 PostgreSQL 16 + Redis）
python scripts/offline_selfcheck.py  # 离线自检（不需要 PG/Redis）
python scripts/run_checks.py     # 迁移 + 测试 + 并发/限流/对账探针 + AC 对照 + 文本卫生扫描
```

`run_checks.py` 把每一步的真实输出写到 `docs/checks/`，并追加 `EXIT=` 行：

| 文件 | 内容 |
| --- | --- |
| `docs/checks/versions.log` | Python / 依赖 / PostgreSQL 16 / Redis 版本 |
| `docs/checks/offline-selfcheck.log` | 纯 Python 规则级自检的逐项 CASE/EXPECT/ACTUAL 与末行 OFFLINE_SELFCHECK_OK |
| `docs/checks/pytest.log` | 27 个用例逐条结果与汇总 |
| `docs/checks/concurrency.log` | HTTP 层 10 并发、数据库层 10 连接并发、10 连接并发取消、40 并发限流 hit，逐条返回与最终计数/行数 |
| `docs/checks/rate-limit.log` | 连续 30 次 200、第 31 次 429 与 `X-RateLimit-Reset` |
| `docs/checks/reconcile.log` | 改错计数 999 / 12 的对账 dry-run、`--apply` 与二次对账输出 |
| `docs/checks/ac-states.log` | AC × 状态项 × 期望值 × 实测值 × 证据文件 |
| `docs/checks/text-scan.log` | 交付物密钥、回环地址、口令、填充词扫描 |

### 8.1 离线自检（不依赖 PostgreSQL / Redis）

`scripts/offline_selfcheck.py` 用纯 Python 复刻接口写路径、对账与限流的判定语义，覆盖：AC1 十次同会员点赞只 +1；AC2 计数 1→0→1 且有效行始终 1 条；AC3 六种不可见状态（removed/rejected/draft/软删/不存在/跨站点）一律拒绝、published 放行；AC4 999→3、12→0 并输出修正条数；限流前 30 次放行、第 31 次拒绝且 `1 <= reset <= 60`。逐项打印 `CASE=... EXPECT=... ACTUAL=...`，任一不符以退出码 1 结束，末行 `OFFLINE_SELFCHECK_OK`。

这是规则级自检，验证的是判定语义；生产路径证据仍是本节的 PostgreSQL 16 + Redis 日志（pytest.log、concurrency.log、rate-limit.log、reconcile.log）。离线自检不建立任何网络连接，因此与隧道和外部服务状态无关。

并发用例有三种独立形态：`tests/test_like_concurrency.py` 用 `asyncio.gather` 同时发 10 个 HTTP 请求（FastAPI 同步端点在线程池执行），另用 10 条独立数据库连接 + 线程屏障同时进入写路径，并用同样方式并发取消 1 条有效点赞；`scripts/concurrency_probe.py` 把三种形态的逐条结果写进证据文件，分别断言点赞后 `like_count = 1`/有效行 1/总行 1、取消后 `like_count = 0`/有效行 0/总行 1。

限流并发：`tests/test_rate_limit.py::test_concurrent_hits_respect_limit` 与 `scripts/concurrency_probe.py` D 段在空窗口下同时发 40 个 hit，断言恰好 30 个放行、10 个拒绝、`ZCARD = 30`。计数在单条 Lua EVAL 内完成，由 Redis 单线程原子执行，不是 GET/SET + INCR 的读改写。另有 `test_allowed_reset_reflects_remaining_window`：连续两次 200 的 reset 单调不增，间隔 1.05 秒后第二次小于 60。

## 9. 对接点

- **会员鉴权**：由会员账号工单提供；本工程用 `X-Member-Id` 请求头做接口桩，接入真实鉴权时替换 `app/deps.py:current_member_id` 依赖即可，点赞逻辑不感知鉴权实现。
- **动态数据**：`member_posts` 由动态发布工单写入；本工程迁移只建联调所需的最小基线（id、org_id、site_id、author_id、title、status、like_count、审计列），接入时以对方的迁移为准。
- **订阅消息**：本单明确不触发，未引入任何消息队列或订阅消息调用。

## 10. 边界与说明

- 对账按「有效点赞记录」为准重算，属于最终一致兜底；接口路径上的计数在同事务内维护，正常不会产生漂移。
- 频率限制的窗口是 60 秒滑动窗口，`X-RateLimit-Reset` 为窗口内最早一次操作滑出的秒数（放行与拒绝路径同一算法，向上取整，最小 1）。
- Redis 不可用时默认降级放行（响应头 `X-RateLimit-Degraded: 1`），可用 `RATE_LIMIT_FAIL_OPEN=0` 改为严格拒绝；该取舍写在 `app/rate_limit.py` 的注释里。
- 所有测试数据均为虚构，仓库不包含客户名称、真实个人信息与任何平台密钥。