# Kiro Score

Kiro Score 是一个积分与账号兑换系统。普通用户注册后由管理员充值积分，用户使用积分兑换上游账号；所有上游兑换请求进入 PostgreSQL 持久化队列，并在全系统范围内严格串行执行。

## 核心能力

- 用户注册、登录和会话管理；
- 管理员充值、扣减和完整积分流水；
- 上游库存手动刷新与兑换前校验；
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

复制 `.env.example` 为 `.env`，填写数据库、管理员明文密码和上游服务凭证，并限制 `.env` 文件访问权限，然后启动：

```bash
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080 --workers 1
```

## Docker

```bash
docker compose pull
docker compose up -d
```

宿主机监听 `0.0.0.0:8790`，可通过 `http://服务器IP:8790/` 直接访问；生产环境仍建议通过 Nginx 或宝塔反向代理 HTTPS，并限制防火墙访问范围。

后台库存定时刷新默认关闭。管理员可在管理端手动刷新库存；系统处理真实兑换订单时仍会在全局锁内查询一次上游库存。
