# Kiro Score

Kiro Score 是一个积分与账号兑换系统。普通用户注册后由管理员充值积分，用户使用积分兑换上游账号；所有上游兑换请求进入 PostgreSQL 持久化队列，并在全系统范围内严格串行执行。

## 核心能力

- 用户注册、登录和会话管理；
- 管理员充值、扣减和完整积分流水；
- 上游库存查询与缓存；
- FIFO 兑换队列和全局单请求锁；
- 全部成功、部分成功、明确失败和未知结果处理；
- 上游超时自动暂停整个兑换队列；
- 用户端、管理端和 Docker 单容器部署。

完整设计见 [开发设计文档](docs/kiro-score-development-plan.md)。

## 本地开发

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[test]"
cd admin-web
npm install
npm run build
```

复制 `.env.example` 为 `.env`，填写数据库、管理员密钥和上游服务凭证，然后启动：

```bash
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080 --workers 1
```

## Docker

```bash
docker compose pull
docker compose up -d
```

宿主机仅监听 `127.0.0.1:8790`，生产环境通过 Nginx 或宝塔反向代理 HTTPS。
