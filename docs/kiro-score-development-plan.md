# Kiro Score 积分兑换系统开发设计文档

> 文档状态：V1 方案草案
> 编制日期：2026-08-21
> 部署目标：Docker 单容器应用 + 外部 PostgreSQL
> Git 仓库：`git@github.com:xiaoasi-2023/kiro-score.git`
> 镜像仓库：`registry.cn-hangzhou.aliyuncs.com/jiangshitong/kiro-score`
> 参考项目：`cloudmail-token-broker` 的多阶段镜像、单容器前后端、环境变量、非 root 运行、只读文件系统和健康检查模式

## 1. 项目概述

Kiro Score 是一个面向普通用户和管理员的积分兑换系统。

普通用户在本系统注册账号、登录、查看积分余额和可兑换库存，并使用本地积分兑换上游 Kiro 平台提供的账号。管理员负责用户管理、积分充值、兑换订单处理、队列控制和异常订单核查。

系统必须满足以下核心约束：

1. 本地用户积分和上游平台积分完全独立记账。
2. 用户浏览器不得直接访问上游接口，也不得接触上游服务账号和密码。
3. 所有兑换请求先进入本地持久化队列。
4. 全系统任何时刻最多只能有一个上游兑换请求正在执行。
5. 同一用户重复请求、不同用户同时请求、多个应用实例同时运行，都不能突破全局单请求限制。
6. 上游返回部分成功时，只扣除实际交付数量对应的本地积分。
7. 上游请求结果不明确时，必须暂停整个兑换队列，禁止自动重试和继续处理后续订单。
8. 所有积分变化必须有不可缺失的积分流水和管理员审计记录。

## 2. 项目范围

### 2.1 V1 包含

- 用户账号密码注册、登录、退出；
- 用户积分余额和冻结积分展示；
- 管理员用户查询、启用、禁用；
- 管理员手工充值、扣减和备注；
- 上游库存手工刷新和兑换前实时校验；
- 用户提交兑换订单；
- FIFO 持久化兑换队列；
- 全局单请求兑换 Worker；
- 全部成功、部分成功、明确失败和未知结果处理；
- 用户兑换记录和账号结果查看、复制、下载；
- 管理端订单、积分流水、队列和审计日志；
- Docker 镜像、Docker Compose、健康检查和生产环境变量配置。

### 2.2 V1 不包含

- 在线支付；
- 用户自主购买积分卡；
- 多级代理、分销和佣金；
- 多个上游服务账号自动调度；
- 自动重试结果未知的上游兑换；
- 横向扩容带来的高并发上游兑换，因为上游兑换始终要求全局串行；
- 将上游账号密码发送到第三方系统。

## 3. 已确认的上游接口

上游基础地址：

```text
https://kiro.ylfc123.com
```

### 3.1 查询余额和库存

```http
POST /api/customer/preview
Content-Type: application/json
```

请求：

```json
{
  "email": "<上游服务账号>",
  "password": "<上游服务密码>"
}
```

已知响应字段：

```json
{
  "customerId": "CUS-EXAMPLE",
  "email": "service@example.com",
  "balance": 377,
  "availableStock": 9025,
  "maxQuantity": 377
}
```

字段解释：

- `balance`：上游服务账号剩余积分；
- `availableStock`：上游实际账号库存；
- `maxQuantity`：上游当前允许该服务账号领取的最大数量，通常等于 `min(balance, availableStock)`；
- 用户端默认展示的“可兑换库存”应以 `maxQuantity` 为基础，而不是直接使用 `availableStock`。

### 3.2 领取账号

```http
POST /api/customer/claim
Content-Type: application/json
```

请求：

```json
{
  "email": "<上游服务账号>",
  "password": "<上游服务密码>",
  "quantity": 10
}
```

从上游现有前端逻辑可确认，响应包含：

```json
{
  "accounts": [],
  "customer": {},
  "transaction": {}
}
```

业务处理必须以 `accounts.length` 作为实际交付数量，不能假设申请数量一定全部成功。

### 3.3 上游调用规则

- `preview` 可以在失败后安全地重新查询；
- `claim` 在没有上游幂等键或交易查询接口的前提下禁止自动重试；
- 上游 HTTP 超时时，即使客户端未收到响应，上游仍可能已经完成领取；
- 上游原始错误正文不得直接返回用户，需映射为本系统错误码；
- 上游请求和响应日志必须脱敏，禁止记录服务密码和已交付账号密码。

## 4. 总体技术方案

### 4.1 推荐技术栈

沿用参考项目的技术模式：

- 后端：Python 3.13、FastAPI、SQLAlchemy 2、psycopg 3、httpx；
- 数据库：PostgreSQL 15 或更高版本；
- 前端：React、TypeScript、Vite；
- 密码哈希：PBKDF2-SHA256 或 Argon2id；
- 敏感数据加密：Fernet 或 AES-GCM；
- 部署：Node 多阶段构建前端，Python slim 运行后端和静态资源；
- 进程：Uvicorn 单进程、单 worker；
- 队列：PostgreSQL 持久化订单队列，不引入 Redis；
- 全局串行：数据库会话级 Advisory Lock + 订单租约 + 全局暂停状态三重保护。

V1 不使用 Redis，原因是 PostgreSQL 已经承担持久化、事务、队列和全局锁职责，部署结构更接近参考项目，也减少额外运维组件。

### 4.2 逻辑架构

```mermaid
flowchart LR
    U["用户浏览器"] --> API["FastAPI 用户接口"]
    A["管理员浏览器"] --> API
    API --> DB[("PostgreSQL")]
    API --> STATIC["React 静态资源"]
    WORKER["全局兑换 Worker"] --> DB
    WORKER --> UPSTREAM["Kiro 上游接口"]
    STOCK["库存刷新任务"] --> UPSTREAM
    STOCK --> DB
```

用户请求只写入本地数据库。只有兑换 Worker 可以调用上游 `claim` 接口。

### 4.3 运行进程

容器内运行一个 Uvicorn 进程：

```text
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080 --workers 1
```

FastAPI lifespan 启动：

- HTTP API；
- 兑换队列 Worker；
- 可选库存定时刷新任务（默认关闭）；
- 优雅停止处理。

即使未来出现多个容器实例，也必须依赖 PostgreSQL 全局锁和订单状态保证只有一个实例能够调用上游 `claim`。

## 5. 核心业务规则

### 5.1 积分规则

- V1 固定 1 个本地积分兑换 1 个账号；
- 用户积分分为 `available_balance` 和 `frozen_balance`；
- 进入队列时从可用积分转入冻结积分；
- 上游成功后从冻结积分中正式扣除；
- 上游部分成功时扣除实际交付数量，未使用部分退回可用积分；
- 明确失败时全部退回；
- 结果未知时继续冻结，等待管理员核查；
- 余额字段禁止由业务代码直接随意修改，所有变化必须通过统一积分账户服务完成。

积分不变量：

```text
available_balance >= 0
frozen_balance >= 0
requested_quantity = 初始冻结积分
charged_points = delivered_quantity
```

### 5.2 库存规则

上游可领取能力：

```text
upstream_redeemable = upstream.maxQuantity
```

本系统排队预占数量：

```text
reserved_quantity = SUM(requested_quantity)
WHERE status IN ('QUEUED', 'PROCESSING', 'UNKNOWN')
```

用户端展示的可兑换库存：

```text
display_available = max(0, upstream_redeemable - reserved_quantity)
```

用户本次最大可兑换数量：

```text
user_max_quantity = min(user.available_balance, display_available, per_order_limit)
```

库存快照只用于展示和接单预检查。Worker 真正执行订单前必须在全局锁内重新调用一次 `preview`。

### 5.3 排队规则

- 所有订单按照 `created_at ASC, id ASC` 先进先出；
- 用户提交后立即得到订单号和排队位置；
- 一个用户可以创建多笔订单，但每笔都会冻结对应积分并进入同一个全局队列；
- 可配置是否限制单个用户同时存在的 `QUEUED` 订单数量；
- 只有 `QUEUED` 状态允许用户取消；
- `PROCESSING`、`UNKNOWN` 状态禁止用户取消；
- 管理员暂停队列后，用户仍可查看订单，但默认禁止继续创建新订单；
- 全局队列暂停时，不允许任何新的上游 `claim` 调用。

## 6. 全局单请求队列设计

### 6.1 订单状态机

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    QUEUED --> CANCELLED: 用户取消
    QUEUED --> PROCESSING: Worker 获得全局锁
    PROCESSING --> SUCCESS: 全部交付
    PROCESSING --> PARTIAL_SUCCESS: 部分交付
    PROCESSING --> FAILED: 上游明确失败
    PROCESSING --> UNKNOWN: 超时或结果不明确
    UNKNOWN --> SUCCESS: 管理员确认成功
    UNKNOWN --> PARTIAL_SUCCESS: 管理员确认部分成功
    UNKNOWN --> FAILED: 管理员确认失败
```

### 6.2 Worker 处理步骤

1. 检查 `supplier_state.queue_paused`；
2. 检查是否存在 `PROCESSING` 或 `UNKNOWN` 订单；
3. 尝试获得 PostgreSQL Advisory Lock；
4. 再次检查暂停状态和处理中订单，避免检查与加锁之间发生竞争；
5. 选择最早的 `QUEUED` 订单；
6. 原子更新为 `PROCESSING`，记录 `processing_started_at`、`worker_id` 和租约；
7. 在持有全局锁期间调用上游 `preview`；
8. 库存不足时将订单明确失败并退回冻结积分；
9. 调用一次上游 `claim`；
10. 保存原始交易编号、加密账号结果和实际交付数量；
11. 完成本地积分结算；
12. 更新库存快照和预占数量；
13. 提交数据库事务；
14. 释放全局锁；
15. 处理下一笔订单。

### 6.3 全局锁

建议使用 PostgreSQL 会话级 Advisory Lock：

```sql
SELECT pg_try_advisory_lock(<固定的64位锁编号>);
```

锁必须使用独立数据库连接持有，并覆盖上游 `preview`、`claim` 和本地结算全过程。

释放：

```sql
SELECT pg_advisory_unlock(<固定的64位锁编号>);
```

不能只依赖以下方式：

- Python 内存互斥锁；
- Uvicorn 单 worker；
- Docker 只启动一个容器；
- 单独的订单状态字段。

这些方式可以作为附加保护，但无法独立防止重启、多实例或人工重复启动。

### 6.4 Worker 租约和心跳

`PROCESSING` 订单记录：

```text
worker_id
processing_started_at
heartbeat_at
lease_expires_at
```

执行上游请求期间定期刷新 `heartbeat_at`。其他实例发现存在有效租约的 `PROCESSING` 订单时，只等待，不处理下一单。

如果租约过期，不能直接重试该订单，也不能处理下一单。必须：

1. 将该订单转为 `UNKNOWN`；
2. 设置 `supplier_state.queue_paused = true`；
3. 写入暂停原因；
4. 等待管理员核查。

### 6.5 超时和未知结果

以下情况统一进入 `UNKNOWN`：

- 上游 `claim` 请求超时；
- 连接中断但无法确认上游是否处理；
- 上游响应无法解析；
- 返回账号数量和交易信息自相矛盾；
- 本地进程在 `PROCESSING` 状态异常退出；
- 已收到上游成功结果，但本地最终结算失败且无法自动恢复。

进入 `UNKNOWN` 后：

```text
当前订单保持积分冻结
queue_paused = true
后续订单保持 QUEUED
禁止自动调用下一笔 claim
禁止自动重试当前 claim
```

管理员必须选择：

- 确认失败并退款；
- 填写实际上游交易编号和交付账号，确认成功；
- 填写实际交付数量，确认部分成功。

处理完成后才能恢复队列。

### 6.6 幂等处理

用户提交兑换时必须携带：

```http
Idempotency-Key: <客户端生成的唯一值>
```

数据库唯一约束：

```text
UNIQUE(user_id, idempotency_key)
```

重复提交返回原订单，不重复冻结积分，也不创建新订单。

本地幂等只能阻止本系统重复创建订单，不能解决上游 `claim` 超时后的不确定性。

## 7. 数据库设计

### 7.1 users

```text
id                    BIGSERIAL PRIMARY KEY
username              VARCHAR(64) UNIQUE NOT NULL
email                 VARCHAR(255) UNIQUE NULL
password_hash         TEXT NOT NULL
role                  VARCHAR(20) NOT NULL DEFAULT 'user'
status                VARCHAR(20) NOT NULL DEFAULT 'active'
last_login_at         TIMESTAMPTZ NULL
created_at            TIMESTAMPTZ NOT NULL
updated_at            TIMESTAMPTZ NOT NULL
```

### 7.2 user_sessions

```text
id                    UUID PRIMARY KEY
user_id               BIGINT NOT NULL
token_hash            CHAR(64) UNIQUE NOT NULL
expires_at            TIMESTAMPTZ NOT NULL
created_at            TIMESTAMPTZ NOT NULL
last_seen_at          TIMESTAMPTZ NOT NULL
```

浏览器只保存随机会话 Token，数据库只保存 Token 哈希。

### 7.3 point_accounts

```text
user_id               BIGINT PRIMARY KEY
available_balance     BIGINT NOT NULL DEFAULT 0
frozen_balance        BIGINT NOT NULL DEFAULT 0
version               BIGINT NOT NULL DEFAULT 0
updated_at            TIMESTAMPTZ NOT NULL
```

数据库约束：

```text
CHECK (available_balance >= 0)
CHECK (frozen_balance >= 0)
```

### 7.4 point_ledger

```text
id                    BIGSERIAL PRIMARY KEY
user_id               BIGINT NOT NULL
type                  VARCHAR(40) NOT NULL
available_delta       BIGINT NOT NULL
frozen_delta          BIGINT NOT NULL
available_after       BIGINT NOT NULL
frozen_after          BIGINT NOT NULL
order_id              BIGINT NULL
admin_user_id         BIGINT NULL
remark                VARCHAR(500) NOT NULL DEFAULT ''
created_at            TIMESTAMPTZ NOT NULL
```

流水类型：

```text
ADMIN_RECHARGE
ADMIN_DEDUCT
REDEEM_FREEZE
REDEEM_CHARGE
REDEEM_REFUND
ORDER_CANCEL_REFUND
UNKNOWN_MANUAL_SETTLEMENT
```

### 7.5 redemption_orders

```text
id                        BIGSERIAL PRIMARY KEY
order_no                  VARCHAR(40) UNIQUE NOT NULL
user_id                   BIGINT NOT NULL
idempotency_key           VARCHAR(128) NOT NULL
requested_quantity        INTEGER NOT NULL
delivered_quantity        INTEGER NOT NULL DEFAULT 0
frozen_points             INTEGER NOT NULL
charged_points            INTEGER NOT NULL DEFAULT 0
status                    VARCHAR(30) NOT NULL
queue_sequence            BIGSERIAL UNIQUE
upstream_transaction_id   VARCHAR(128) NULL
upstream_customer_id      VARCHAR(128) NULL
worker_id                 VARCHAR(128) NULL
processing_started_at     TIMESTAMPTZ NULL
heartbeat_at              TIMESTAMPTZ NULL
lease_expires_at          TIMESTAMPTZ NULL
completed_at              TIMESTAMPTZ NULL
failure_code              VARCHAR(80) NULL
failure_message           VARCHAR(500) NULL
created_at                TIMESTAMPTZ NOT NULL
updated_at                TIMESTAMPTZ NOT NULL
```

约束和索引：

```text
UNIQUE(user_id, idempotency_key)
INDEX(status, queue_sequence)
CHECK(requested_quantity > 0)
CHECK(delivered_quantity >= 0)
CHECK(delivered_quantity <= requested_quantity)
```

### 7.6 delivered_accounts

```text
id                    BIGSERIAL PRIMARY KEY
order_id              BIGINT NOT NULL
user_id               BIGINT NOT NULL
account_index         INTEGER NOT NULL
encrypted_payload     BYTEA NOT NULL
payload_fingerprint   CHAR(64) NOT NULL
created_at            TIMESTAMPTZ NOT NULL
viewed_at             TIMESTAMPTZ NULL
```

账号结果整体加密存储，`payload_fingerprint` 用于检测重复账号但不能还原原文。

### 7.7 supplier_state

V1 固定只有一行：

```text
id                    SMALLINT PRIMARY KEY DEFAULT 1
customer_id           VARCHAR(128) NULL
upstream_balance      BIGINT NOT NULL DEFAULT 0
available_stock       BIGINT NOT NULL DEFAULT 0
max_quantity          BIGINT NOT NULL DEFAULT 0
reserved_quantity     BIGINT NOT NULL DEFAULT 0
queue_paused          BOOLEAN NOT NULL DEFAULT false
pause_reason          VARCHAR(500) NOT NULL DEFAULT ''
snapshot_status       VARCHAR(20) NOT NULL DEFAULT 'unknown'
snapshot_at           TIMESTAMPTZ NULL
updated_at            TIMESTAMPTZ NOT NULL
```

### 7.8 admin_audit_logs

```text
id                    BIGSERIAL PRIMARY KEY
admin_user_id         BIGINT NOT NULL
action                VARCHAR(80) NOT NULL
target_type           VARCHAR(40) NOT NULL
target_id             VARCHAR(128) NOT NULL
request_id            VARCHAR(64) NOT NULL
detail_json           JSONB NOT NULL
ip_address            INET NULL
created_at            TIMESTAMPTZ NOT NULL
```

管理员充值、扣分、暂停、恢复、处理未知订单都必须写入审计日志。

## 8. API 设计

统一响应格式：

```json
{
  "code": "OK",
  "message": "success",
  "data": {}
}
```

统一请求追踪头：

```http
X-Request-ID: <服务端生成或沿用客户端值>
```

### 8.1 用户认证

```text
POST /user-api/auth/register
POST /user-api/auth/login
POST /user-api/auth/logout
GET  /user-api/auth/session
```

注册：

```json
{
  "username": "demo-user",
  "password": "<用户密码>"
}
```

登录成功后使用 `HttpOnly`、`Secure`、`SameSite=Lax` Cookie。

### 8.2 用户首页

```text
GET /user-api/overview
```

响应：

```json
{
  "code": "OK",
  "message": "success",
  "data": {
    "points": {
      "available": 100,
      "frozen": 10
    },
    "inventory": {
      "upstreamStock": 9025,
      "upstreamRedeemable": 377,
      "reserved": 50,
      "available": 327,
      "snapshotAt": "2026-08-21T14:30:00+08:00",
      "stale": false
    },
    "queue": {
      "paused": false,
      "pendingOrders": 5
    },
    "maxRedeemQuantity": 100
  }
}
```

普通用户可不展示 `upstreamStock` 和 `upstreamRedeemable`，只展示最终 `available`。

### 8.3 创建兑换订单

```text
POST /user-api/redemptions
Idempotency-Key: <唯一值>
```

请求：

```json
{
  "quantity": 10
}
```

成功使用 HTTP `202 Accepted`：

```json
{
  "code": "REDEMPTION_QUEUED",
  "message": "兑换请求已进入队列",
  "data": {
    "orderNo": "R202608210001",
    "status": "QUEUED",
    "queuePosition": 3,
    "requestedQuantity": 10,
    "frozenPoints": 10
  }
}
```

### 8.4 查询和取消订单

```text
GET  /user-api/redemptions
GET  /user-api/redemptions/{orderNo}
GET  /user-api/redemptions/{orderNo}/queue
POST /user-api/redemptions/{orderNo}/cancel
GET  /user-api/redemptions/{orderNo}/accounts
GET  /user-api/redemptions/{orderNo}/download
```

只有订单所属用户可以访问交付结果。

### 8.5 管理员接口

```text
POST /admin-api/auth/login
POST /admin-api/auth/logout
GET  /admin-api/overview
GET  /admin-api/users
GET  /admin-api/users/{userId}
POST /admin-api/users/{userId}/points
POST /admin-api/users/{userId}/status
GET  /admin-api/point-ledger
GET  /admin-api/redemptions
GET  /admin-api/redemptions/{orderNo}
POST /admin-api/redemptions/{orderNo}/resolve
GET  /admin-api/queue
POST /admin-api/queue/pause
POST /admin-api/queue/resume
POST /admin-api/upstream/refresh
GET  /admin-api/audit-logs
```

管理员充值请求：

```json
{
  "operation": "add",
  "points": 100,
  "remark": "订单 ABC123 充值"
}
```

未知订单人工处理必须要求管理员填写核查说明，并进行二次确认。

### 8.6 主要错误码

```text
AUTH_REQUIRED
INVALID_CREDENTIALS
USER_DISABLED
INVALID_QUANTITY
INSUFFICIENT_POINTS
INVENTORY_UNAVAILABLE
INVENTORY_SNAPSHOT_STALE
QUEUE_PAUSED
ORDER_ALREADY_PROCESSING
ORDER_NOT_CANCELLABLE
IDEMPOTENCY_CONFLICT
UPSTREAM_AUTH_FAILED
UPSTREAM_REJECTED
UPSTREAM_RESULT_UNKNOWN
INTERNAL_ERROR
```

## 9. 前端页面设计

### 9.1 用户端

页面：

- 登录；
- 注册；
- 用户首页；
- 兑换确认；
- 排队状态；
- 兑换历史；
- 账号结果详情。

用户首页核心卡片：

```text
可用积分
冻结积分
可兑换库存
我的排队订单
```

排队状态展示：

```text
排队中：当前前方还有 2 笔订单
处理中：正在向上游申请账号，请勿重复提交
队列暂停：存在待核查订单，管理员处理后自动继续
```

前端每 3 至 5 秒轮询订单状态。V1 不强制使用 WebSocket。

### 9.2 管理端

页面：

- 管理员登录；
- 仪表盘；
- 用户列表和用户详情；
- 积分充值与流水；
- 兑换订单；
- 队列监控；
- 未知订单处理；
- 上游库存状态；
- 审计日志。

管理端首页必须突出显示：

- 队列是否暂停；
- 当前 `PROCESSING` 或 `UNKNOWN` 订单；
- 等待订单数量；
- 上游积分、库存和可兑换数量；
- 最近一次库存更新时间；
- 最近上游错误。

## 10. 上游适配器设计

统一封装：

```text
KiroSupplierClient.preview()
KiroSupplierClient.claim(quantity)
```

职责：

- 添加基础地址和鉴权字段；
- 设置连接、读取和总请求超时；
- 校验 HTTP 状态码和 JSON 结构；
- 将上游错误转换为内部异常；
- 对日志字段脱敏；
- 校验 `accounts.length`、交易编号和客户余额；
- 不在 client 内部自动重试 `claim`。

建议超时：

```text
preview 总超时：10 秒
claim 总超时：60 秒
```

具体值需要通过真实接口联调确认。

## 11. 安全设计

### 11.1 密码和会话

- 用户密码和管理员密码使用强哈希；
- 禁止保存用户明文密码；
- 会话 Token 使用安全随机数，数据库只保存哈希；
- Cookie 开启 `HttpOnly`、`Secure` 和 `SameSite=Lax`；
- 登录、注册和兑换接口配置频率限制；
- 管理端接口校验管理员角色；
- 对修改类请求启用 CSRF 防护或严格同源校验。

### 11.2 上游凭证

- 上游账号密码只保存在 `.env` 或生产密钥管理系统；
- 不通过管理页面回显密码；
- 不写入 Git、镜像、数据库普通字段或日志；
- 更换上游密码后只更新部署环境变量并重建容器。

### 11.3 交付账号

- 使用 `DATA_ENCRYPTION_KEY` 加密存储；
- 日志不得输出完整账号结果；
- 下载接口要求当前登录用户和订单归属一致；
- 管理员查看账号结果也要写审计日志；
- 可在后续版本增加“首次查看后隐藏密码”或定期清理策略。

## 12. 日志与监控

结构化日志字段：

```text
timestamp
level
request_id
user_id
order_no
worker_id
event
duration_ms
error_code
```

严禁记录：

- 用户登录密码；
- 上游服务密码；
- Session Token；
- 完整交付账号密码；
- 数据加密密钥。

关键业务事件：

```text
redemption_queued
redemption_processing
upstream_preview_completed
upstream_claim_started
upstream_claim_completed
redemption_succeeded
redemption_partial
redemption_failed
redemption_unknown
queue_paused
queue_resumed
points_adjusted
```

## 13. Docker 部署设计

### 13.1 目录结构

```text
kiro-score/
├── app/
│   ├── api/
│   ├── auth/
│   ├── database/
│   ├── points/
│   ├── redemption/
│   ├── supplier/
│   ├── admin/
│   ├── config.py
│   └── main.py
├── admin-web/
│   └── src/
├── scripts/
│   ├── generate_secrets.py
│   └── reconcile_order.py
├── test/
├── docs/
├── Dockerfile
├── docker-entrypoint.sh
├── docker-compose.yml
├── .env.example
├── pyproject.toml
└── README.md
```

用户端和管理端可以共用同一个 React 工程，根据入口路由加载不同页面：

```text
/user/
/admin/
```

### 13.2 Dockerfile 模式

参考 `cloudmail-token-broker`：

1. `node:22-alpine` 构建 React；
2. `python:3.13-slim` 运行 FastAPI；
3. 将前端 `dist` 复制到 Python 运行镜像；
4. 安装 `gosu`；
5. 创建固定 UID/GID 的非 root 用户；
6. Entrypoint 从 root 降权；
7. Uvicorn 使用一个 worker。

示意：

```dockerfile
FROM node:22-alpine AS web-build
WORKDIR /src/admin-web
COPY admin-web/package.json admin-web/package-lock.json ./
RUN npm ci
COPY admin-web ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ADMIN_STATIC_DIR=/app/admin

WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
COPY scripts ./scripts
COPY --from=web-build /src/admin-web/dist ./admin
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN apt-get update \
    && apt-get install -y --no-install-recommends gosu \
    && rm -rf /var/lib/apt/lists/* \
    && chmod +x /usr/local/bin/docker-entrypoint.sh \
    && pip install --no-cache-dir . \
    && addgroup --system --gid 10001 kiro \
    && adduser --system --uid 10001 --ingroup kiro --no-create-home kiro

EXPOSE 8080
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1", "--no-access-log"]
```

### 13.3 Docker Compose 模式

V1 与参考项目一样，只编排应用容器，PostgreSQL 使用宿主机或独立数据库服务。

```yaml
services:
  kiro-score:
    image: ${IMAGE_NAME:?please set IMAGE_NAME in .env}
    pull_policy: always
    container_name: kiro-score
    restart: unless-stopped
    init: true
    env_file:
      - .env
    extra_hosts:
      - "host.docker.internal:host-gateway"
    ports:
      - "0.0.0.0:8790:8080"
    security_opt:
      - no-new-privileges:true
    read_only: true
    tmpfs:
      - /tmp:size=32m,mode=1777
    stop_grace_period: 60s
    healthcheck:
      test:
        - CMD-SHELL
        - >-
          python -c "import json, urllib.request;
          body=json.load(urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3));
          assert body.get('ok') is True"
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 15s
    logging:
      driver: json-file
      options:
        max-size: "20m"
        max-file: "3"
```

宿主机 `8790` 监听所有网卡，可通过 `http://服务器IP:8790/` 直接访问；生产环境仍建议由宝塔或 Nginx 提供 HTTPS 反向代理，并通过防火墙限制访问来源。

### 13.4 环境变量

`.env.example` 规划：

```dotenv
IMAGE_NAME=registry.cn-hangzhou.aliyuncs.com/jiangshitong/kiro-score:latest

APP_ENABLED=true
LOG_LEVEL=INFO
DATABASE_URL=postgresql://数据库用户:数据库密码@host.docker.internal:5432/kiro_score?connect_timeout=10

DATA_ENCRYPTION_KEY=<至少32字节随机值>
SESSION_SECRET=<另一条至少32字节随机值>
SESSION_TTL_SECONDS=28800
COOKIE_SECURE=true

ADMIN_USERNAME=admin
ADMIN_PASSWORD=<管理员明文密码>
ADMIN_LOGIN_RATE_LIMIT_PER_MINUTE=10

USER_REGISTRATION_ENABLED=true
USER_LOGIN_RATE_LIMIT_PER_MINUTE=20
REDEMPTION_CREATE_RATE_LIMIT_PER_MINUTE=10
REDEMPTION_MAX_QUANTITY_PER_ORDER=50
USER_MAX_QUEUED_ORDERS=5
INVENTORY_SNAPSHOT_STALE_SECONDS=0

UPSTREAM_BASE_URL=https://kiro.ylfc123.com
UPSTREAM_CUSTOMER_EMAIL=<上游服务账号>
UPSTREAM_CUSTOMER_PASSWORD=<上游服务密码>
UPSTREAM_PREVIEW_TIMEOUT_SECONDS=10
UPSTREAM_CLAIM_TIMEOUT_SECONDS=60
UPSTREAM_STOCK_AUTO_REFRESH_ENABLED=false
UPSTREAM_STOCK_CACHE_SECONDS=30

QUEUE_WORKER_ENABLED=true
QUEUE_POLL_INTERVAL_SECONDS=1
QUEUE_ADVISORY_LOCK_KEY=<固定64位整数>
QUEUE_LEASE_SECONDS=90
QUEUE_HEARTBEAT_SECONDS=10
QUEUE_PAUSE_ON_UNKNOWN=true
```

生产要求：

- `DATA_ENCRYPTION_KEY` 和 `SESSION_SECRET` 必须不同；
- `.env` 权限设置为仅部署用户可读；
- `.env` 不提交 Git；
- 上游密码不得出现在镜像构建参数中；
- PostgreSQL 密码包含特殊字符时必须进行 URL 编码。

### 13.5 健康检查

```text
GET /healthz
GET /readyz
```

`/healthz` 返回应用和数据库基本存活状态：

```json
{
  "ok": true,
  "service": "kiro-score",
  "database": true,
  "queueWorkerEnabled": true,
  "queuePaused": false
}
```

队列暂停属于业务保护状态，不应让整个容器变成 unhealthy，否则 Docker 反复重启可能干扰人工核查。

`/readyz` 用于发布和流量切换，数据库不可用时返回非 200。

### 13.6 Git 与镜像发布约定

代码仓库：

```text
git@github.com:xiaoasi-2023/kiro-score.git
```

阿里云镜像仓库：

```text
registry.cn-hangzhou.aliyuncs.com/jiangshitong/kiro-score
```

镜像同时发布以下标签：

```text
latest                              主分支最新稳定构建
v1.0.0                              正式版本标签
sha-<Git短提交号>                   可精确追踪的提交镜像
```

生产部署推荐固定正式版本或提交标签：

```dotenv
IMAGE_NAME=registry.cn-hangzhou.aliyuncs.com/jiangshitong/kiro-score:v1.0.0
```

`latest` 可用于首次测试和开发环境，生产更新和回滚不能只依赖 `latest`。

Docker 镜像 OCI 标签建议包含：

```dockerfile
LABEL org.opencontainers.image.title="Kiro Score" \
    org.opencontainers.image.description="Kiro account points and serialized redemption service" \
    org.opencontainers.image.source="https://github.com/xiaoasi-2023/kiro-score"
```

发布流水线的基本顺序：

1. 运行后端测试和前端构建；
2. 构建 Docker 镜像；
3. 使用 Mock 上游运行全局并发为 1 的集成测试；
4. 推送 `sha-<Git短提交号>` 标签；
5. 正式版本额外推送 `vX.Y.Z`；
6. 主分支稳定构建更新 `latest`；
7. 生产服务器使用明确镜像标签执行更新。

### 13.7 启停和优雅退出

收到 `SIGTERM` 时：

1. HTTP 接口停止接受新的兑换订单；
2. Worker 不再领取下一笔订单；
3. 当前未调用 `claim` 时可以安全退出；
4. 当前已经调用 `claim` 时等待请求完成；
5. 超过优雅退出时间仍未完成，则下次启动按过期 `PROCESSING` 订单处理为 `UNKNOWN` 并暂停队列。

## 14. 数据库初始化与升级

- 应用启动时执行受控的增量 Schema Migration；
- 使用 `schema_version` 或 Alembic 管理版本；
- 禁止生产启动时执行破坏性重建；
- 数据库迁移必须可重复执行；
- 升级前备份 `.env` 和 PostgreSQL；
- 密钥不得在升级时重新生成，否则历史交付账号无法解密。

首次启动：

1. 校验必需环境变量；
2. 初始化数据库结构；
3. 创建或更新唯一管理员；
4. 检测残留 `PROCESSING` 订单；
5. 如存在无法确认的处理中订单，转换为 `UNKNOWN` 并暂停队列；
6. 启动库存刷新和兑换 Worker。

## 15. 测试方案

### 15.1 单元测试

- 用户密码哈希和登录；
- 积分充值、冻结、扣除、退款；
- 余额不能变成负数；
- 幂等键重复提交；
- FIFO 排序；
- 库存预占计算；
- 上游响应解析；
- 账号结果加解密；
- 队列状态机合法转换。

### 15.2 并发测试

必须覆盖以下验收用例：

1. 同一用户并发提交 100 个请求；
2. 100 个用户同时各提交一个请求；
3. 两个 Worker 实例同时启动；
4. 两个应用容器同时启动；
5. Worker 处理期间应用重启；
6. 管理员暂停队列时仍有用户提交。

Mock 上游需要统计正在执行的 `claim` 数量：

```text
max_concurrent_upstream_claims 必须始终等于 1
```

### 15.3 异常测试

- 上游库存不足；
- 上游返回 401/403；
- 上游返回 500；
- 上游超时；
- 上游返回非 JSON；
- 上游少发账号；
- 上游多发账号；
- 上游返回重复账号；
- 上游成功后本地数据库短暂故障；
- 容器在 `claim` 请求中被终止；
- PostgreSQL Advisory Lock 连接断开。

关键预期：只要结果不明确，队列必须暂停，后续订单不能调用上游。

### 15.4 Docker 验证

```text
docker build 成功
容器以非 root 用户运行
只读文件系统可正常启动
/healthz 返回成功
数据库迁移成功
前端路由可访问
重启后队列状态不丢失
日志轮转配置生效
```

## 16. 部署流程

### 16.1 首次部署

1. 创建 PostgreSQL 数据库和专用账号；
2. 创建部署目录；
3. 上传 `docker-compose.yml` 和 `.env`；
4. 生成数据加密密钥和会话密钥；
5. 配置管理员密码哈希和上游凭证；
6. 拉取镜像；
7. 启动容器；
8. 检查 `/healthz`；
9. 登录管理端刷新上游库存；
10. 创建测试用户并充值少量积分；
11. 使用 1 个账号完成真实小额兑换闭环；
12. 检查积分流水、订单、交付结果和上游余额变化。

### 16.2 更新部署

```bash
docker compose pull
docker compose up -d --force-recreate
docker compose ps
docker compose logs --tail=200 kiro-score
```

更新前必须确认：

- 当前没有 `PROCESSING` 订单；
- 如有处理中的订单，先暂停队列并等待完成；
- 数据库已备份；
- `.env` 和加密密钥已备份；
- 新版本数据库迁移兼容现有数据。

### 16.3 回滚

- 保留上一版本镜像标签，不只使用 `latest`；
- 数据库迁移必须说明是否可向下兼容；
- 回滚前暂停兑换队列；
- 不确定订单优先转为 `UNKNOWN`；
- 禁止通过清空订单表或积分表解决升级问题。

## 17. 开发阶段划分

### 阶段一：项目骨架和 Docker

- FastAPI、React、PostgreSQL 项目结构；
- Dockerfile、Entrypoint、Compose；
- 配置校验、数据库初始化、健康检查；
- 用户和管理员登录。

### 阶段二：积分系统

- 用户管理；
- 积分账户；
- 管理员充值和扣减；
- 积分流水和审计日志；
- 并发余额测试。

### 阶段三：上游和库存

- `preview` 适配器；
- 库存快照；
- 用户首页库存；
- 管理端上游状态；
- 脱敏日志。

### 阶段四：全局兑换队列

- 兑换订单；
- 积分冻结；
- Advisory Lock；
- FIFO Worker；
- 部分成功；
- 超时暂停；
- 重启恢复和人工核查。

### 阶段五：前端完善

- 用户兑换流程；
- 排队位置；
- 账号结果；
- 管理员队列和异常订单处理；
- 响应式页面和错误提示。

### 阶段六：联调和发布

- Mock 上游全量自动化测试；
- 真实上游小数量联调；
- Docker 生产环境测试；
- 备份、升级、回滚演练；
- 发布 V1。

## 18. V1 验收标准

V1 上线必须同时满足：

1. 用户能够注册、登录并查看本地积分；
2. 管理员能够充值并看到完整积分流水；
3. 用户能够看到经过排队预占扣减后的可兑换库存；
4. 所有兑换请求进入持久化 FIFO 队列；
5. 100 个并发兑换请求下，上游 `claim` 最大并发数始终为 1；
6. 用户重复提交不会重复冻结积分；
7. 上游部分成功时本地积分结算正确；
8. 上游超时时订单进入 `UNKNOWN` 且整个队列暂停；
9. 容器重启后订单、积分和队列状态完整保留；
10. 上游凭证和账号密码不会出现在前端、普通日志或 Git 中；
11. Docker 容器以非 root、只读文件系统模式正常运行；
12. 管理员能够人工处理未知订单并安全恢复队列。

## 19. 开发前需要最终确认的业务项

以下项目不影响整体架构，但编码前需要确定默认值：

- 用户登录名使用纯用户名，还是必须使用邮箱；
- 是否允许一个用户同时排队多笔订单；
- 单笔最大兑换数量；
- 排队订单是否允许用户取消；
- 交付账号是否允许长期重复查看；
- 管理员是否允许扣减用户积分；
- 上游是否存在交易查询或幂等接口；
- 上游账号结果的完整字段结构；
- 生产域名和宿主机映射端口。

在上述项目未确认前，V1 推荐默认值为：用户名登录、每用户最多 5 笔排队订单、单笔最多 50 个、仅 `QUEUED` 可取消、账号结果加密后允许用户重复查看、管理员可充值和扣减但必须填写备注。
