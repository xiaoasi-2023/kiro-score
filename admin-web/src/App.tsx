import { FormEvent, ReactNode, useCallback, useEffect, useState } from 'react'
import { adminApi, DeliveredAccount, getErrorMessage, Overview, RedemptionOrder, userApi, UserRecord } from './api'

type IconName = 'mark' | 'home' | 'exchange' | 'orders' | 'users' | 'queue' | 'audit' | 'logout' | 'refresh' | 'arrow' | 'copy' | 'download' | 'menu' | 'close' | 'plus' | 'pause' | 'play' | 'search' | 'shield' | 'box'

function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  const paths: Record<IconName, ReactNode> = {
    mark: <><path d="M5 3h10l5 9-5 9H5L0 12z"/><path d="M8 7v10M8 12h6M15 7l-4 5 4 5"/></>,
    home: <><path d="m3 10 9-7 9 7"/><path d="M5 9v11h14V9M9 20v-7h6v7"/></>,
    exchange: <><path d="M4 7h13l-3-3M20 17H7l3 3"/><path d="m14 4 3 3-3 3M10 14l-3 3 3 3"/></>,
    orders: <><path d="M5 3h14v18H5z"/><path d="M9 8h6M9 12h6M9 16h4"/></>,
    users: <><circle cx="9" cy="8" r="4"/><path d="M2 21c0-4 3-7 7-7s7 3 7 7M16 5c3 0 5 2 5 5M17 14c3 1 5 3 5 7"/></>,
    queue: <><path d="M4 6h12M4 12h16M4 18h9"/><circle cx="19" cy="6" r="2"/><circle cx="16" cy="18" r="2"/></>,
    audit: <><path d="M4 4h16v16H4z"/><path d="M8 9h8M8 13h5M8 17h3"/></>,
    logout: <><path d="M10 4H4v16h6M14 8l4 4-4 4M8 12h10"/></>,
    refresh: <><path d="M20 6v5h-5M4 18v-5h5"/><path d="M18 10a7 7 0 0 0-12-3L4 11M6 14a7 7 0 0 0 12 3l2-4"/></>,
    arrow: <><path d="M5 12h14M14 7l5 5-5 5"/></>,
    copy: <><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></>,
    download: <><path d="M12 3v12M7 10l5 5 5-5"/><path d="M5 21h14"/></>,
    menu: <path d="M4 7h16M4 12h16M4 17h16"/>,
    close: <path d="m5 5 14 14M19 5 5 19"/>,
    plus: <path d="M12 5v14M5 12h14"/>,
    pause: <path d="M8 5v14M16 5v14"/>,
    play: <path d="m8 5 11 7-11 7z"/>,
    search: <><circle cx="11" cy="11" r="7"/><path d="m16 16 5 5"/></>,
    shield: <><path d="M12 3 4 6v5c0 5 3 8 8 10 5-2 8-5 8-10V6z"/><path d="m9 12 2 2 4-5"/></>,
    box: <><path d="m3 7 9-4 9 4-9 4zM3 7v10l9 4 9-4V7M12 11v10"/></>,
  }
  return <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}

function navigate(path: string) {
  window.history.pushState({}, '', path)
  window.dispatchEvent(new PopStateEvent('popstate'))
}

function usePath() {
  const [path, setPath] = useState(window.location.pathname)
  useEffect(() => {
    const update = () => setPath(window.location.pathname)
    window.addEventListener('popstate', update)
    return () => window.removeEventListener('popstate', update)
  }, [])
  return path.replace(/\/+$/, '') || '/'
}

function LinkButton({ to, children, className = '' }: { to: string; children: ReactNode; className?: string }) {
  return <a href={to} className={className} onClick={(event) => { event.preventDefault(); navigate(to) }}>{children}</a>
}

function formatNumber(value: unknown) {
  const number = Number(value ?? 0)
  return Number.isFinite(number) ? new Intl.NumberFormat('zh-CN').format(number) : '—'
}

function formatTime(value: unknown) {
  if (!value) return '—'
  const date = new Date(String(value))
  return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date)
}

function getValue(record: Record<string, unknown> | undefined, paths: string[], fallback: unknown = 0): unknown {
  if (!record) return fallback
  for (const path of paths) {
    let current: unknown = record
    for (const segment of path.split('.')) current = current && typeof current === 'object' ? (current as Record<string, unknown>)[segment] : undefined
    if (current !== undefined && current !== null) return current
  }
  return fallback
}

const STATUS: Record<string, { label: string; tone: string }> = {
  QUEUED: { label: '排队中', tone: 'amber' },
  PROCESSING: { label: '处理中', tone: 'blue' },
  SUCCESS: { label: '兑换成功', tone: 'green' },
  PARTIAL_SUCCESS: { label: '部分成功', tone: 'violet' },
  FAILED: { label: '兑换失败', tone: 'red' },
  UNKNOWN: { label: '待人工核查', tone: 'red' },
  CANCELLED: { label: '已取消', tone: 'muted' },
}

function StatusBadge({ status }: { status: string }) {
  const item = STATUS[status] ?? { label: status || '未知', tone: 'muted' }
  return <span className={`status status-${item.tone}`}><i />{item.label}</span>
}

function Loading({ label = '正在加载数据' }: { label?: string }) {
  return <div className="loading" role="status"><span className="loader" />{label}</div>
}

function Empty({ title, detail }: { title: string; detail: string }) {
  return <div className="empty"><span className="empty-symbol">∅</span><strong>{title}</strong><p>{detail}</p></div>
}

function Notice({ tone = 'info', children }: { tone?: 'info' | 'danger' | 'success'; children: ReactNode }) {
  return <div className={`notice notice-${tone}`} role={tone === 'danger' ? 'alert' : 'status'}>{children}</div>
}

function Dialog({ title, eyebrow, onClose, children, wide = false }: { title: string; eyebrow?: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const close = (event: KeyboardEvent) => event.key === 'Escape' && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [onClose])
  return <div className="dialog-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section className={`dialog ${wide ? 'dialog-wide' : ''}`} role="dialog" aria-modal="true" aria-labelledby="dialog-title">
      <header><div>{eyebrow && <span className="eyebrow">{eyebrow}</span>}<h2 id="dialog-title">{title}</h2></div><button className="icon-button" onClick={onClose} aria-label="关闭"><Icon name="close" /></button></header>
      {children}
    </section>
  </div>
}

function AuthPage({ mode, admin = false }: { mode: 'login' | 'register'; admin?: boolean }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const isRegister = mode === 'register'

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError('')
    if (username.trim().length < 3) return setError('用户名至少需要 3 个字符')
    if (password.length < 6) return setError('密码至少需要 6 个字符')
    if (isRegister && password !== confirm) return setError('两次输入的密码不一致')
    setBusy(true)
    try {
      if (admin) {
        await adminApi.login(username.trim(), password)
        sessionStorage.setItem('kiro-admin-session', '1')
        navigate('/admin/overview')
      } else if (isRegister) {
        await userApi.register(username.trim(), password)
        navigate('/user/dashboard')
      } else {
        await userApi.login(username.trim(), password)
        navigate('/user/dashboard')
      }
    } catch (reason) {
      setError(getErrorMessage(reason))
    } finally {
      setBusy(false)
    }
  }

  return <main className={`auth-page ${admin ? 'auth-admin' : ''}`}>
    <div className="auth-art" aria-hidden="true">
      <div className="auth-orbit orbit-one" /><div className="auth-orbit orbit-two" />
      <div className="auth-art-copy"><div className="brand-lockup"><span className="brand-mark"><Icon name="mark" size={28} /></span><b>KIRO SCORE</b></div><span className="serial">EXCHANGE TERMINAL · 01</span></div>
      <div className="auth-hero">
        <p>{admin ? 'CONTROL DESK' : 'POINTS TO ACCESS'}</p>
        <h1>{admin ? <>保持队列<br />有序运转。</> : <>每一分，都有<br />清晰去处。</>}</h1>
        <div className="auth-proof"><span>单通道串行兑换</span><span>积分全程可追溯</span><span>敏感数据安全交付</span></div>
      </div>
      <div className="signal-lines"><i /><i /><i /><i /><i /></div>
    </div>
    <section className="auth-panel">
      <div className="auth-form-wrap">
        <span className="eyebrow">{admin ? '管理员身份验证' : isRegister ? '创建兑换账户' : '欢迎回到兑换站'}</span>
        <h2>{admin ? '进入控制台' : isRegister ? '注册账户' : '账户登录'}</h2>
        <p className="auth-lead">{admin ? '管理积分、订单和全局兑换队列。' : isRegister ? '注册后由管理员充值积分，即可排队兑换。' : '查看积分、库存和每一笔兑换进度。'}</p>
        <form onSubmit={submit} className="auth-form">
          <label><span>用户名</span><input autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="输入用户名" /></label>
          <label><span>密码</span><input type="password" autoComplete={isRegister ? 'new-password' : 'current-password'} value={password} onChange={(e) => setPassword(e.target.value)} placeholder="至少 6 个字符" /></label>
          {isRegister && <label><span>确认密码</span><input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="再次输入密码" /></label>}
          {error && <Notice tone="danger">{error}</Notice>}
          <button className="button button-primary button-large" disabled={busy}>{busy ? <><span className="mini-loader" />正在验证</> : <>{isRegister ? '创建账户' : '安全登录'}<Icon name="arrow" /></>}</button>
        </form>
        {!admin && <p className="auth-switch">{isRegister ? '已经有账户？' : '还没有账户？'} <LinkButton to={isRegister ? '/user/login' : '/user/register'}>{isRegister ? '直接登录' : '立即注册'}</LinkButton></p>}
        <div className="auth-foot"><Icon name="shield" size={16} />密码与会话信息均通过安全连接传输</div>
      </div>
      <LinkButton className="admin-entry" to={admin ? '/user/login' : '/admin/login'}>{admin ? '返回用户端' : '管理员入口'} <span>↗</span></LinkButton>
    </section>
  </main>
}

const userNav = [
  { to: '/user/dashboard', icon: 'home' as IconName, label: '总览' },
  { to: '/user/redeem', icon: 'exchange' as IconName, label: '兑换账号' },
  { to: '/user/orders', icon: 'orders' as IconName, label: '兑换记录' },
]
const adminNav = [
  { to: '/admin/overview', icon: 'home' as IconName, label: '控制台' },
  { to: '/admin/users', icon: 'users' as IconName, label: '用户与积分' },
  { to: '/admin/orders', icon: 'orders' as IconName, label: '兑换订单' },
  { to: '/admin/queue', icon: 'queue' as IconName, label: '队列与上游' },
  { to: '/admin/audit', icon: 'audit' as IconName, label: '审计日志' },
]

function AppShell({ admin = false, path, children, onLogout }: { admin?: boolean; path: string; children: ReactNode; onLogout: () => void }) {
  const [open, setOpen] = useState(false)
  const nav = admin ? adminNav : userNav
  return <div className={`app-frame ${admin ? 'admin-frame' : ''}`}>
    <aside className={`sidebar ${open ? 'sidebar-open' : ''}`}>
      <div className="sidebar-top">
        <LinkButton to={admin ? '/admin/overview' : '/user/dashboard'} className="sidebar-brand"><span className="brand-mark"><Icon name="mark" size={25} /></span><span><b>KIRO</b><small>{admin ? 'CONTROL DESK' : 'SCORE'}</small></span></LinkButton>
        <button className="icon-button mobile-close" onClick={() => setOpen(false)} aria-label="关闭菜单"><Icon name="close" /></button>
      </div>
      <div className="environment"><i />{admin ? 'ADMIN CHANNEL' : 'EXCHANGE ONLINE'}</div>
      <nav aria-label={admin ? '管理端导航' : '用户端导航'}>{nav.map(item => <LinkButton key={item.to} to={item.to} className={path.startsWith(item.to) ? 'active' : ''}><Icon name={item.icon} /><span>{item.label}</span></LinkButton>)}</nav>
      <div className="sidebar-foot">
        <div className="secure-note"><Icon name="shield" size={18} /><span><b>安全兑换通道</b><small>全局单请求队列保护中</small></span></div>
        <button className="sidebar-logout" onClick={onLogout}><Icon name="logout" />退出登录</button>
      </div>
    </aside>
    {open && <div className="mobile-shade" onClick={() => setOpen(false)} />}
    <div className="main-column">
      <header className="mobile-header"><button className="icon-button" onClick={() => setOpen(true)} aria-label="打开菜单"><Icon name="menu" /></button><span className="mobile-wordmark">KIRO <b>{admin ? 'CONTROL' : 'SCORE'}</b></span><span className="online-dot" /></header>
      <main className="app-main">{children}</main>
    </div>
  </div>
}

function PageHead({ eyebrow, title, description, action }: { eyebrow: string; title: string; description: string; action?: ReactNode }) {
  return <header className="page-head"><div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{description}</p></div>{action && <div className="page-actions">{action}</div>}</header>
}

function StatCard({ label, value, unit, meta, tone = 'ink', icon }: { label: string; value: ReactNode; unit?: string; meta: ReactNode; tone?: string; icon: IconName }) {
  return <article className={`stat-card stat-${tone}`}><div className="stat-top"><span>{label}</span><i><Icon name={icon} size={19} /></i></div><div className="stat-value">{value}<small>{unit}</small></div><div className="stat-meta">{meta}</div></article>
}

function UserDashboard({ openRedeem }: { openRedeem: () => void }) {
  const [overview, setOverview] = useState<Overview | null>(null)
  const [orders, setOrders] = useState<RedemptionOrder[]>([])
  const [error, setError] = useState('')
  const load = useCallback(async (quiet = false) => {
    try {
      const [nextOverview, nextOrders] = await Promise.all([userApi.overview(), userApi.orders()])
      setOverview(nextOverview); setOrders(nextOrders); setError('')
    } catch (reason) { if (!quiet) setError(getErrorMessage(reason)) }
  }, [])
  useEffect(() => { void load(); const timer = window.setInterval(() => void load(true), 5000); return () => clearInterval(timer) }, [load])
  if (!overview && !error) return <Loading />

  const queueOrder = orders.find(order => ['QUEUED', 'PROCESSING', 'UNKNOWN'].includes(order.status))
  return <>
    <PageHead eyebrow="我的兑换站" title="账户总览" description="积分、库存和排队进度，都在这里保持同步。" action={<button className="button button-quiet" onClick={() => load()}><Icon name="refresh" />刷新数据</button>} />
    {error && <Notice tone="danger">{error}</Notice>}
    {overview?.queue.paused && <div className="queue-alert"><div className="queue-alert-icon"><Icon name="pause" /></div><div><strong>兑换队列暂时停靠</strong><p>{overview.queue.pauseReason || '存在需要管理员核查的订单，恢复后将继续按顺序处理。'}</p></div><StatusBadge status="UNKNOWN" /></div>}
    <section className="stats-grid">
      <StatCard label="可用积分" value={formatNumber(overview?.points.available)} unit="分" meta="可立即用于兑换" tone="acid" icon="mark" />
      <StatCard label="冻结积分" value={formatNumber(overview?.points.frozen)} unit="分" meta="正在排队或处理" tone="ink" icon="shield" />
      <StatCard label="可兑换库存" value={formatNumber(overview?.inventory.available)} unit="个" meta={overview?.inventory.stale ? '库存快照可能已过期' : `更新于 ${formatTime(overview?.inventory.snapshotAt)}`} tone="cream" icon="box" />
      <StatCard label="我的兑换上限" value={formatNumber(overview?.maxRedeemQuantity)} unit="个" meta="已综合积分与库存" tone="orange" icon="exchange" />
    </section>
    <section className="dashboard-split">
      <article className="panel redeem-callout">
        <div className="callout-index">01</div><div><span className="eyebrow">READY TO EXCHANGE</span><h2>把积分兑换成账号</h2><p>请求会先进入本地队列。系统始终只向上游发送一个兑换请求，避免重复与冲突。</p></div>
        <button className="button button-primary button-large" onClick={openRedeem} disabled={!overview || overview.maxRedeemQuantity < 1 || overview.queue.paused}>发起兑换<Icon name="arrow" /></button>
      </article>
      <article className="panel queue-card">
        <div className="panel-head"><div><span className="eyebrow">LIVE QUEUE</span><h2>队列状态</h2></div><span className={`signal ${overview?.queue.paused ? 'signal-stop' : ''}`}><i />{overview?.queue.paused ? '已暂停' : '运行中'}</span></div>
        {queueOrder ? <div className="active-order"><div className="active-track"><i className="done"/><span/><i className={queueOrder.status !== 'QUEUED' ? 'done' : ''}/><span/><i className={['SUCCESS','PARTIAL_SUCCESS'].includes(queueOrder.status) ? 'done' : ''}/></div><div className="active-row"><div><small>订单</small><b>{queueOrder.orderNo}</b></div><StatusBadge status={queueOrder.status} /></div><p>{queueOrder.status === 'QUEUED' ? `前方还有 ${queueOrder.ordersAhead ?? Math.max(0, (queueOrder.queuePosition ?? 1) - 1)} 笔订单` : queueOrder.status === 'PROCESSING' ? '正在向上游申请，请勿重复提交' : '结果需要管理员人工核查'}</p><LinkButton to={`/user/orders/${queueOrder.orderNo}`} className="text-link">查看实时进度 <Icon name="arrow" size={16}/></LinkButton></div> : <Empty title="当前没有排队订单" detail={`系统内共有 ${overview?.queue.pendingOrders ?? 0} 笔订单等待处理`} />}
      </article>
    </section>
    <RecentOrders orders={orders.slice(0, 5)} />
  </>
}

function RecentOrders({ orders }: { orders: RedemptionOrder[] }) {
  return <section className="panel table-panel"><div className="panel-head"><div><span className="eyebrow">RECENT ACTIVITY</span><h2>最近兑换</h2></div><LinkButton to="/user/orders" className="text-link">查看全部 <Icon name="arrow" size={16}/></LinkButton></div>{orders.length ? <OrderTable orders={orders} /> : <Empty title="还没有兑换记录" detail="完成充值后，你可以从这里发起第一笔兑换。" />}</section>
}

function OrderTable({ orders, admin = false, onSelect }: { orders: RedemptionOrder[]; admin?: boolean; onSelect?: (order: RedemptionOrder) => void }) {
  return <div className="table-wrap"><table><thead><tr><th>订单编号</th>{admin && <th>用户</th>}<th>申请 / 交付</th><th>状态</th><th>创建时间</th><th><span className="sr-only">操作</span></th></tr></thead><tbody>{orders.map(order => <tr key={order.orderNo}><td><b className="order-no">{order.orderNo}</b></td>{admin && <td>{order.username || `用户 #${order.userId ?? '—'}`}</td>}<td><span className="quantity-pair">{formatNumber(order.requestedQuantity)} <i>/</i> {formatNumber(order.deliveredQuantity)}</span></td><td><StatusBadge status={order.status} /></td><td>{formatTime(order.createdAt)}</td><td><button className="row-action" onClick={() => onSelect ? onSelect(order) : navigate(`/user/orders/${order.orderNo}`)} aria-label={`查看订单 ${order.orderNo}`}><Icon name="arrow" size={17}/></button></td></tr>)}</tbody></table></div>
}

function RedeemPanel({ overview: provided, onDone }: { overview?: Overview | null; onDone?: (order: RedemptionOrder) => void }) {
  const [overview, setOverview] = useState<Overview | null>(provided ?? null)
  const [quantity, setQuantity] = useState(1)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { if (!provided) userApi.overview().then(setOverview).catch(reason => setError(getErrorMessage(reason))) }, [provided])
  const max = overview?.maxRedeemQuantity ?? 0
  async function submit(event: FormEvent) {
    event.preventDefault(); setError('')
    if (!Number.isInteger(quantity) || quantity < 1 || quantity > max) return setError(`请输入 1 至 ${max} 之间的整数`)
    setBusy(true)
    try {
      const key = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`
      const order = await userApi.redeem(quantity, key)
      onDone ? onDone(order) : navigate(`/user/orders/${order.orderNo}`)
    } catch (reason) { setError(getErrorMessage(reason)) } finally { setBusy(false) }
  }
  return <form onSubmit={submit} className="redeem-form">
    {overview?.queue.paused && <Notice tone="danger">队列当前已暂停，暂时无法提交新兑换。</Notice>}
    <div className="exchange-equation"><div><small>本次消耗</small><b>{formatNumber(quantity)}<em>积分</em></b></div><span><Icon name="arrow" size={25}/></span><div><small>预计获得</small><b>{formatNumber(quantity)}<em>账号</em></b></div></div>
    <label className="field-label"><span>兑换数量</span><small>最多可兑换 {formatNumber(max)} 个</small></label>
    <div className="number-stepper"><button type="button" onClick={() => setQuantity(Math.max(1, quantity - 1))} aria-label="减少数量">−</button><input type="number" min="1" max={max} step="1" value={quantity} onChange={e => setQuantity(Number(e.target.value))} /><button type="button" onClick={() => setQuantity(Math.min(max, quantity + 1))} aria-label="增加数量">＋</button></div>
    <div className="quick-values">{[1, 5, 10, max].filter((value, index, values) => value > 0 && values.indexOf(value) === index).map(value => <button type="button" key={value} onClick={() => setQuantity(value)} className={quantity === value ? 'active' : ''}>{value === max ? '全部可兑' : `${value} 个`}</button>)}</div>
    <div className="redeem-rules"><div><span>积分余额</span><b>{formatNumber(overview?.points.available)} 分</b></div><div><span>库存余量</span><b>{formatNumber(overview?.inventory.available)} 个</b></div><div><span>提交后</span><b>积分立即冻结</b></div></div>
    {error && <Notice tone="danger">{error}</Notice>}
    <button className="button button-primary button-large button-full" disabled={busy || max < 1 || overview?.queue.paused}>{busy ? <><span className="mini-loader" />正在提交</> : <>确认并进入队列 <Icon name="arrow" /></>}</button>
    <p className="form-caption"><Icon name="shield" size={15}/>系统按提交顺序逐笔处理；处理中请勿重复提交。</p>
  </form>
}

function RedeemPage() {
  return <><PageHead eyebrow="ACCOUNT EXCHANGE" title="兑换账号" description="选择数量，积分将被冻结并进入全局串行队列。" /><section className="redeem-layout"><article className="panel redeem-main"><div className="panel-head"><div><span className="eyebrow">NEW REQUEST</span><h2>新建兑换</h2></div><span className="step-chip">STEP 01 / 01</span></div><RedeemPanel /></article><aside className="process-aside"><span className="eyebrow">HOW IT WORKS</span><h2>一条安全的<br />兑换通道</h2>{[['01','冻结积分','防止排队期间重复消费'],['02','进入队列','所有用户严格按顺序等待'],['03','单笔请求','同一时刻仅调用一次上游'],['04','交付结果','按实际交付数量结算']].map(([n,t,d]) => <div className="process-item" key={n}><b>{n}</b><div><strong>{t}</strong><p>{d}</p></div></div>)}</aside></section></>
}

function UserOrdersPage() {
  const [orders, setOrders] = useState<RedemptionOrder[]>([])
  const [loading, setLoading] = useState(true)
  const [filter, setFilter] = useState('ALL')
  const [error, setError] = useState('')
  const load = useCallback(async () => { try { setOrders(await userApi.orders()); setError('') } catch (reason) { setError(getErrorMessage(reason)) } finally { setLoading(false) } }, [])
  useEffect(() => { void load() }, [load])
  const visible = filter === 'ALL' ? orders : orders.filter(order => filter === 'ACTIVE' ? ['QUEUED','PROCESSING','UNKNOWN'].includes(order.status) : order.status === filter)
  return <><PageHead eyebrow="EXCHANGE HISTORY" title="兑换记录" description="查询排队进度、交付结果和历史积分结算。" action={<button className="button button-primary" onClick={() => navigate('/user/redeem')}><Icon name="plus" />发起兑换</button>} />
    <div className="filter-bar">{[['ALL','全部'],['ACTIVE','进行中'],['SUCCESS','已成功'],['FAILED','失败 / 取消']].map(([key,label]) => <button key={key} className={filter === key ? 'active' : ''} onClick={() => setFilter(key)}>{label}<span>{key === 'ALL' ? orders.length : orders.filter(o => key === 'ACTIVE' ? ['QUEUED','PROCESSING','UNKNOWN'].includes(o.status) : key === 'FAILED' ? ['FAILED','CANCELLED'].includes(o.status) : o.status === key).length}</span></button>)}</div>
    <section className="panel table-panel">{error && <Notice tone="danger">{error}</Notice>}{loading ? <Loading /> : visible.length ? <OrderTable orders={visible} /> : <Empty title="没有符合条件的订单" detail="切换筛选条件，或发起一笔新的兑换。" />}</section>
  </>
}

function UserOrderDetail({ orderNo }: { orderNo: string }) {
  const [order, setOrder] = useState<RedemptionOrder | null>(null)
  const [accounts, setAccounts] = useState<DeliveredAccount[]>([])
  const [error, setError] = useState('')
  const [copied, setCopied] = useState('')
  const load = useCallback(async () => {
    try {
      const next = await userApi.order(orderNo); setOrder(next); setError('')
      if (['SUCCESS','PARTIAL_SUCCESS'].includes(next.status)) setAccounts(await userApi.accounts(orderNo))
    } catch (reason) { setError(getErrorMessage(reason)) }
  }, [orderNo])
  useEffect(() => { void load(); const timer = window.setInterval(() => void load(), 4000); return () => clearInterval(timer) }, [load])
  async function cancel() { if (!confirm('确定取消这笔排队订单吗？冻结积分将原路退回。')) return; try { await userApi.cancel(orderNo); await load() } catch (reason) { setError(getErrorMessage(reason)) } }
  async function copy(text: string, id: string) { await navigator.clipboard.writeText(text); setCopied(id); setTimeout(() => setCopied(''), 1500) }
  return <><PageHead eyebrow="ORDER DETAIL" title={orderNo} description="订单状态与交付结果会自动更新。" action={<LinkButton to="/user/orders" className="button button-quiet">返回记录</LinkButton>} />
    {error && <Notice tone="danger">{error}</Notice>}{!order ? <Loading /> : <>
      <section className="order-hero panel"><div><StatusBadge status={order.status}/><h2>{STATUS[order.status]?.label || order.status}</h2><p>{order.status === 'QUEUED' ? `当前前方还有 ${order.ordersAhead ?? Math.max(0, (order.queuePosition ?? 1) - 1)} 笔订单` : order.status === 'PROCESSING' ? '系统正在向上游申请账号，请耐心等待。' : order.status === 'UNKNOWN' ? '上游结果暂不明确，队列已暂停并等待管理员核查。' : order.status === 'SUCCESS' ? '账号已成功交付，请及时妥善保存。' : order.failureMessage || '订单已结束。'}</p></div><div className="order-big-number"><small>申请数量</small><b>{formatNumber(order.requestedQuantity)}</b></div></section>
      <section className="detail-grid"><article className="panel detail-list"><div className="panel-head"><h2>订单信息</h2></div>{[['订单编号',order.orderNo],['申请数量',`${formatNumber(order.requestedQuantity)} 个`],['实际交付',`${formatNumber(order.deliveredQuantity)} 个`],['冻结积分',`${formatNumber(order.frozenPoints)} 分`],['实际扣除',`${formatNumber(order.chargedPoints)} 分`],['创建时间',formatTime(order.createdAt)],['完成时间',formatTime(order.completedAt)]].map(([label,value]) => <div className="detail-row" key={String(label)}><span>{label}</span><b>{value}</b></div>)}{order.status === 'QUEUED' && <button className="button button-danger button-full" onClick={cancel}>取消排队并退回积分</button>}</article>
        <article className="panel timeline-panel"><div className="panel-head"><h2>处理进度</h2></div><div className="timeline">{[['订单已提交','积分已冻结并获得队列序号',true],['调用上游','全局通道逐笔发起请求',order.status !== 'QUEUED'],['完成结算','按实际交付数量扣除积分',['SUCCESS','PARTIAL_SUCCESS','FAILED','CANCELLED'].includes(order.status)]].map(([title,desc,done], index) => <div className={done ? 'done' : ''} key={String(title)}><i>{done ? '✓' : index + 1}</i><span><b>{title}</b><small>{desc}</small></span></div>)}</div></article>
      </section>
      {accounts.length > 0 && <section className="panel accounts-panel"><div className="panel-head"><div><span className="eyebrow">DELIVERED ACCOUNTS</span><h2>已交付账号</h2></div><a className="button button-quiet" href={userApi.downloadUrl(orderNo)}><Icon name="download" />下载全部</a></div><Notice>账号属于敏感信息，请勿在公共设备保存或通过不安全渠道转发。</Notice><div className="account-list">{accounts.map((account,index) => { const user = String(account.email || account.username || account.account || '—'); const pass = String(account.password || '—'); return <div className="account-row" key={account.id ?? index}><span className="account-index">{String(index + 1).padStart(2,'0')}</span><div><small>账号</small><code>{user}</code></div><button onClick={() => copy(user, `u${index}`)} className="copy-button"><Icon name="copy" size={16}/>{copied === `u${index}` ? '已复制' : '复制'}</button><div><small>密码</small><code>{pass}</code></div><button onClick={() => copy(pass, `p${index}`)} className="copy-button"><Icon name="copy" size={16}/>{copied === `p${index}` ? '已复制' : '复制'}</button></div>})}</div></section>}
    </>}</>
}

function AdminOverview() {
  const [data, setData] = useState<Record<string, unknown>>()
  const [error, setError] = useState('')
  const load = useCallback(async () => { try { setData(await adminApi.overview()); setError('') } catch (reason) { setError(getErrorMessage(reason)) } }, [])
  useEffect(() => { void load(); const timer = setInterval(() => void load(), 5000); return () => clearInterval(timer) }, [load])
  if (!data && !error) return <Loading />
  const paused = Boolean(getValue(data, ['queue.paused','supplier.queuePaused','queuePaused'], false))
  const latestOrders = (getValue(data, ['recentOrders','orders'], []) as RedemptionOrder[]) || []
  const active = getValue(data, ['queue.processingOrder','processingOrder','activeOrder'], null) as RedemptionOrder | null
  return <><PageHead eyebrow="OPERATIONS OVERVIEW" title="控制台" description="监控积分负债、兑换队列和上游供应状态。" action={<><span className={`signal ${paused ? 'signal-stop' : ''}`}><i />{paused ? '队列已暂停' : '系统运行中'}</span><button className="button button-quiet" onClick={load}><Icon name="refresh" />刷新</button></>} />
    {error && <Notice tone="danger">{error}</Notice>}
    {paused && <div className="queue-alert admin-alert"><div className="queue-alert-icon"><Icon name="pause" /></div><div><strong>全局兑换队列已暂停</strong><p>{String(getValue(data, ['queue.pauseReason','supplier.pauseReason','pauseReason'], '请优先处理 UNKNOWN 订单或检查上游状态。'))}</p></div><LinkButton className="button button-light" to="/admin/queue">立即处理</LinkButton></div>}
    <section className="stats-grid admin-stats">
      <StatCard label="等待订单" value={formatNumber(getValue(data,['queue.pendingOrders','pendingOrders','queuedCount']))} unit="笔" meta="严格按 FIFO 顺序" tone="orange" icon="queue" />
      <StatCard label="处理中" value={formatNumber(getValue(data,['queue.processingOrders','processingOrders','processingCount']))} unit="笔" meta="全局上限始终为 1" tone="ink" icon="exchange" />
      <StatCard label="上游可兑换" value={formatNumber(getValue(data,['supplier.maxQuantity','inventory.upstreamRedeemable','maxQuantity']))} unit="个" meta={`总库存 ${formatNumber(getValue(data,['supplier.availableStock','inventory.upstreamStock','availableStock']))}`} tone="acid" icon="box" />
      <StatCard label="上游余额" value={formatNumber(getValue(data,['supplier.balance','inventory.upstreamBalance','upstreamBalance']))} unit="分" meta={`更新于 ${formatTime(getValue(data,['supplier.snapshotAt','inventory.snapshotAt','snapshotAt'],null))}`} tone="cream" icon="mark" />
    </section>
    <section className="dashboard-split admin-dashboard-split">
      <article className="panel live-operation"><div className="panel-head"><div><span className="eyebrow">ACTIVE OPERATION</span><h2>当前通道</h2></div><span className="channel-id">CHANNEL 01</span></div>{active ? <div className="operation-body"><div className="pulse-core"><i/><span/></div><div><StatusBadge status={active.status}/><h3>{active.orderNo}</h3><p>{active.username || `用户 #${active.userId ?? '—'}`} · 申请 {formatNumber(active.requestedQuantity)} 个</p><small>开始于 {formatTime(active.updatedAt || active.createdAt)}</small></div></div> : <Empty title="当前通道空闲" detail="Worker 将自动获取队列中的下一笔订单。" />}</article>
      <article className="panel system-checks"><div className="panel-head"><div><span className="eyebrow">SYSTEM CHECK</span><h2>运行状态</h2></div></div>{[['队列 Worker',getValue(data,['health.worker','workerStatus'],'online')],['数据库连接',getValue(data,['health.database','databaseStatus'],'online')],['上游快照',getValue(data,['supplier.snapshotStatus','snapshotStatus'],'unknown')],['待核查订单',getValue(data,['queue.unknownOrders','unknownOrders','unknownCount'],0)]].map(([label,value]) => <div className="check-row" key={String(label)}><span>{String(label)}</span><b><i className={['online','fresh','ok',0,'0'].includes(value as never) ? '' : 'warn'}/>{String(value)}</b></div>)}</article>
    </section>
    <section className="panel table-panel"><div className="panel-head"><div><span className="eyebrow">RECENT ORDERS</span><h2>最近订单</h2></div><LinkButton className="text-link" to="/admin/orders">查看全部 <Icon name="arrow" size={16}/></LinkButton></div>{latestOrders.length ? <OrderTable orders={latestOrders.slice(0,5)} admin onSelect={o => navigate(`/admin/orders?order=${o.orderNo}`)} /> : <Empty title="暂无最近订单" detail="新订单进入系统后会显示在这里。" />}</section>
  </>
}

function AdminUsers() {
  const [users, setUsers] = useState<UserRecord[]>([])
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<UserRecord | null>(null)
  const [operation, setOperation] = useState<'add'|'deduct'>('add')
  const [points, setPoints] = useState(100)
  const [remark, setRemark] = useState('')
  const [error, setError] = useState('')
  const load = useCallback(async (q = query) => { try { setUsers(await adminApi.users(q)); setError('') } catch (reason) { setError(getErrorMessage(reason)) } finally { setLoading(false) } }, [query])
  useEffect(() => { void load('') }, []) // eslint-disable-line react-hooks/exhaustive-deps
  async function adjust(event: FormEvent) { event.preventDefault(); if (!selected) return; if (!remark.trim()) return setError('请填写积分调整备注'); try { await adminApi.adjustPoints(selected.id, operation, points, remark.trim()); setSelected(null); setRemark(''); await load() } catch (reason) { setError(getErrorMessage(reason)) } }
  async function toggleStatus(user: UserRecord) { if (!confirm(`确定${user.status === 'active' ? '停用' : '启用'}用户 ${user.username}？`)) return; try { await adminApi.setUserStatus(user.id, user.status === 'active' ? 'disabled' : 'active'); await load() } catch (reason) { setError(getErrorMessage(reason)) } }
  return <><PageHead eyebrow="USER ACCOUNTS" title="用户与积分" description="查询用户余额，充值或扣减积分，并保留完整操作流水。" />
    <section className="toolbar"><form className="search-box" onSubmit={e => { e.preventDefault(); void load() }}><Icon name="search"/><input value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索用户名或邮箱" aria-label="搜索用户"/><button>搜索</button></form><span>共 {users.length} 位用户</span></section>
    {error && <Notice tone="danger">{error}</Notice>}
    <section className="panel table-panel">{loading ? <Loading/> : users.length ? <div className="table-wrap"><table><thead><tr><th>用户</th><th>可用积分</th><th>冻结积分</th><th>状态</th><th>最近登录</th><th>操作</th></tr></thead><tbody>{users.map(user => { const available = user.points?.available ?? user.availableBalance ?? 0; const frozen = user.points?.frozen ?? user.frozenBalance ?? 0; return <tr key={user.id}><td><div className="user-cell"><span>{user.username.slice(0,1).toUpperCase()}</span><div><b>{user.username}</b><small>{user.email || `UID ${user.id}`}</small></div></div></td><td><b>{formatNumber(available)}</b></td><td>{formatNumber(frozen)}</td><td><span className={`status ${user.status === 'active' ? 'status-green' : 'status-red'}`}><i/>{user.status === 'active' ? '正常' : '已停用'}</span></td><td>{formatTime(user.lastLoginAt)}</td><td><div className="table-actions"><button className="text-button" onClick={() => { setSelected(user); setOperation('add'); setError('') }}>调整积分</button><button className="text-button muted" onClick={() => toggleStatus(user)}>{user.status === 'active' ? '停用' : '启用'}</button></div></td></tr>})}</tbody></table></div> : <Empty title="没有找到用户" detail="尝试更换搜索关键词。"/>}</section>
    {selected && <Dialog title={`调整 ${selected.username} 的积分`} eyebrow="POINT ADJUSTMENT" onClose={() => setSelected(null)}><form className="dialog-form" onSubmit={adjust}><div className="segment-control"><button type="button" className={operation === 'add' ? 'active' : ''} onClick={() => setOperation('add')}>充值积分</button><button type="button" className={operation === 'deduct' ? 'active danger' : ''} onClick={() => setOperation('deduct')}>扣减积分</button></div><label><span>积分数量</span><input type="number" min="1" value={points} onChange={e => setPoints(Number(e.target.value))}/></label><label><span>操作备注 <em>必填</em></span><textarea value={remark} onChange={e => setRemark(e.target.value)} placeholder="例如：订单 ABC123 充值" rows={3}/></label>{error && <Notice tone="danger">{error}</Notice>}<div className="dialog-actions"><button type="button" className="button button-quiet" onClick={() => setSelected(null)}>取消</button><button className={`button ${operation === 'deduct' ? 'button-danger' : 'button-primary'}`}>确认{operation === 'add' ? '充值' : '扣减'}</button></div></form></Dialog>}
  </>
}

function AdminOrders() {
  const initialOrder = new URLSearchParams(window.location.search).get('order')
  const [orders, setOrders] = useState<RedemptionOrder[]>([])
  const [filter, setFilter] = useState('')
  const [selected, setSelected] = useState<RedemptionOrder | null>(null)
  const [resolution, setResolution] = useState<'success'|'failed'>('success')
  const [delivered, setDelivered] = useState(0)
  const [upstreamTransactionId, setUpstreamTransactionId] = useState('')
  const [remark, setRemark] = useState('')
  const [error, setError] = useState('')
  const load = useCallback(async () => { try { const list = await adminApi.orders(filter); setOrders(list); if (initialOrder && !selected) setSelected(list.find(o => o.orderNo === initialOrder) ?? null); setError('') } catch(reason) { setError(getErrorMessage(reason)) } }, [filter, initialOrder, selected])
  useEffect(() => { void load() }, [filter]) // eslint-disable-line react-hooks/exhaustive-deps
  function choose(order: RedemptionOrder) { setSelected(order); setDelivered(order.deliveredQuantity || order.requestedQuantity); setUpstreamTransactionId(order.upstreamTransactionId || ''); setRemark(''); setError('') }
  async function resolve(event: FormEvent) { event.preventDefault(); if (!selected || !remark.trim()) return setError('人工处理必须填写核查说明'); if (resolution === 'success' && !upstreamTransactionId.trim()) return setError('确认交付时必须填写上游流水编号'); if (!confirm('这是敏感结算操作。确认核查结果与填写数量准确无误？')) return; const outcome = resolution === 'failed' ? 'failed' : delivered === selected.requestedQuantity ? 'success' : 'partial_success'; try { await adminApi.resolve(selected.orderNo,outcome,resolution === 'success' ? delivered : 0,upstreamTransactionId.trim(),remark.trim()); setSelected(null); await load() } catch(reason) { setError(getErrorMessage(reason)) } }
  const filters = [['','全部'],['QUEUED','排队中'],['PROCESSING','处理中'],['UNKNOWN','待核查'],['SUCCESS','已成功'],['FAILED','失败']]
  return <><PageHead eyebrow="REDEMPTION ORDERS" title="兑换订单" description="查看全局订单流转，并处理结果未知的异常订单。" />
    <div className="filter-bar">{filters.map(([key,label]) => <button key={key} className={filter === key ? 'active' : ''} onClick={() => setFilter(key)}>{label}</button>)}</div>{error && <Notice tone="danger">{error}</Notice>}
    <section className="panel table-panel">{orders.length ? <OrderTable orders={orders} admin onSelect={choose}/> : <Empty title="暂无订单" detail="当前筛选条件下没有兑换订单。"/>}</section>
    {selected && <Dialog title={selected.orderNo} eyebrow="ORDER INSPECTION" wide onClose={() => setSelected(null)}><div className="order-dialog-grid"><div className="detail-list compact">{[['用户',selected.username || `用户 #${selected.userId ?? '—'}`],['状态',STATUS[selected.status]?.label || selected.status],['申请数量',`${selected.requestedQuantity} 个`],['已交付',`${selected.deliveredQuantity} 个`],['冻结积分',`${selected.frozenPoints ?? 0} 分`],['上游流水',selected.upstreamTransactionId || '—'],['创建时间',formatTime(selected.createdAt)],['失败原因',selected.failureMessage || '—']].map(([l,v]) => <div className="detail-row" key={String(l)}><span>{l}</span><b>{v}</b></div>)}</div>{selected.status === 'UNKNOWN' ? <form className="dialog-form resolve-form" onSubmit={resolve}><Notice tone="danger">未知结果订单会阻塞整个队列。请先核查上游交易记录，再执行结算。</Notice><div className="segment-control"><button type="button" className={resolution === 'success' ? 'active' : ''} onClick={() => setResolution('success')}>确认已交付</button><button type="button" className={resolution === 'failed' ? 'active danger' : ''} onClick={() => setResolution('failed')}>确认未交付</button></div>{resolution === 'success' && <><label><span>实际交付数量</span><input type="number" min="1" max={selected.requestedQuantity} value={delivered} onChange={e => setDelivered(Number(e.target.value))}/></label><label><span>上游流水编号 <em>必填</em></span><input value={upstreamTransactionId} onChange={e => setUpstreamTransactionId(e.target.value)} placeholder="填写核查到的上游交易编号"/></label></>}<label><span>核查说明 <em>必填</em></span><textarea rows={4} value={remark} onChange={e => setRemark(e.target.value)} placeholder="记录核查时间、上游流水与判断依据"/></label><button className="button button-primary button-full">二次确认并结算</button></form> : <div className="order-state-message"><Icon name="shield" size={35}/><h3>订单无需人工处理</h3><p>只有状态为“待人工核查”的订单可以执行手动结算。</p></div>}</div></Dialog>}
  </>
}

function AdminQueue() {
  const [data, setData] = useState<Record<string,unknown>>()
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const load = useCallback(async () => { try { setData(await adminApi.queue()); setError('') } catch(reason) { setError(getErrorMessage(reason)) } }, [])
  useEffect(() => { void load(); const timer=setInterval(() => void load(),5000); return () => clearInterval(timer)},[load])
  const paused = Boolean(getValue(data,['paused','queuePaused'],false))
  async function pauseOrResume() { const note = prompt(paused ? '请输入恢复队列的核查说明：' : '请输入暂停队列的原因：'); if (!note?.trim()) return; setBusy('queue'); try { paused ? await adminApi.resumeQueue(note.trim()) : await adminApi.pauseQueue(note.trim()); await load() } catch(reason) { setError(getErrorMessage(reason)) } finally { setBusy('') } }
  async function refresh() { setBusy('refresh'); try { await adminApi.refreshUpstream(); await load() } catch(reason) { setError(getErrorMessage(reason)) } finally { setBusy('') } }
  const queued = getValue(data,['pendingOrders','queuedCount','queue.pendingOrders'],0)
  return <><PageHead eyebrow="SERIAL QUEUE" title="队列与上游" description="一条通道、一个请求。监控 Worker、租约和库存快照。" action={<button className="button button-quiet" onClick={refresh} disabled={!!busy}><Icon name="refresh" />{busy === 'refresh' ? '正在查询上游' : '刷新上游库存'}</button>} />
    {error && <Notice tone="danger">{error}</Notice>}
    <section className={`queue-console ${paused ? 'is-paused' : ''}`}><div className="queue-console-copy"><span className="eyebrow">GLOBAL QUEUE SWITCH</span><h2>{paused ? '队列已暂停' : '队列正在运行'}</h2><p>{paused ? String(getValue(data,['pauseReason'],'等待管理员处理后恢复。')) : 'Worker 将严格按照队列序号，一次处理一笔上游兑换。'}</p><button className={`button ${paused ? 'button-primary' : 'button-light'}`} onClick={pauseOrResume} disabled={!!busy}><Icon name={paused ? 'play' : 'pause'}/>{paused ? '恢复队列' : '手动暂停'}</button></div><div className="queue-visual" aria-hidden="true"><div className="channel-line"><i/><i/><i/></div><div className="channel-gate"><span>{paused ? 'PAUSED' : 'ONE AT A TIME'}</span><b>{formatNumber(queued)}</b><small>WAITING</small></div></div></section>
    <section className="queue-metrics"><article className="panel"><span className="eyebrow">QUEUE DEPTH</span><b>{formatNumber(queued)}</b><p>等待处理订单</p></article><article className="panel"><span className="eyebrow">PROCESSING</span><b>{formatNumber(getValue(data,['processingOrders','processingCount'],0))}</b><p>上限固定为 1</p></article><article className="panel"><span className="eyebrow">UNKNOWN</span><b>{formatNumber(getValue(data,['unknownOrders','unknownCount'],0))}</b><p>待人工核查</p></article></section>
    <section className="supplier-card panel"><div className="panel-head"><div><span className="eyebrow">UPSTREAM SUPPLIER</span><h2>上游供应状态</h2></div><span className={`status ${String(getValue(data,['snapshotStatus'],'unknown')) === 'fresh' ? 'status-green':'status-amber'}`}><i/>{String(getValue(data,['snapshotStatus'],'unknown')).toUpperCase()}</span></div><div className="supplier-grid"><div><small>客户编号</small><b>{String(getValue(data,['customerId'],'—'))}</b></div><div><small>上游积分</small><b>{formatNumber(getValue(data,['upstreamBalance','balance']))}</b></div><div><small>总库存</small><b>{formatNumber(getValue(data,['availableStock']))}</b></div><div><small>上游可兑换</small><b>{formatNumber(getValue(data,['maxQuantity']))}</b></div><div><small>队列预占</small><b>{formatNumber(getValue(data,['reservedQuantity','reserved']))}</b></div><div><small>快照时间</small><b>{formatTime(getValue(data,['snapshotAt'],null))}</b></div></div></section>
  </>
}

function AdminAudit() {
  const [logs,setLogs]=useState<Record<string,unknown>[]>([])
  const [ledger,setLedger]=useState<Record<string,unknown>[]>([])
  const [tab,setTab]=useState<'audit'|'ledger'>('audit')
  const [error,setError]=useState('')
  useEffect(() => { Promise.all([adminApi.auditLogs(),adminApi.ledger()]).then(([a,l])=>{setLogs(a);setLedger(l)}).catch(reason=>setError(getErrorMessage(reason))) },[])
  const rows=tab==='audit'?logs:ledger
  return <><PageHead eyebrow="TRACE & COMPLIANCE" title="审计与流水" description="每次积分调整和队列操作都有迹可循。" />
    <div className="segment-control page-segments"><button className={tab==='audit'?'active':''} onClick={()=>setTab('audit')}>管理审计</button><button className={tab==='ledger'?'active':''} onClick={()=>setTab('ledger')}>积分流水</button></div>{error&&<Notice tone="danger">{error}</Notice>}
    <section className="panel audit-list">{rows.length ? rows.map((row,index)=><article key={String(row.id ?? index)}><div className="audit-symbol">{tab==='audit'?'A':'¥'}</div><div className="audit-main"><div><b>{String(getValue(row,tab==='audit'?['action']:['type'],'—'))}</b><span>{formatTime(getValue(row,['createdAt']))}</span></div><p>{String(getValue(row,tab==='audit'?['detail','remark','targetType']:['remark'],'无备注'))}</p></div><div className="audit-tail">{tab==='audit'?<><small>目标</small><b>{String(getValue(row,['targetId','targetType'],'—'))}</b></>:<><small>可用变动</small><b className={Number(getValue(row,['availableDelta']))>=0?'positive':'negative'}>{Number(getValue(row,['availableDelta']))>=0?'+':''}{formatNumber(getValue(row,['availableDelta']))}</b></>}</div></article>) : <Empty title="暂无记录" detail="管理操作与积分变化将在这里留痕。"/>}</section>
  </>
}

function UserApp({ path }: { path: string }) {
  const [checking, setChecking] = useState(!['/user/login','/user/register'].includes(path))
  useEffect(() => { if (!['/user/login','/user/register'].includes(path)) userApi.session().then(()=>setChecking(false)).catch(()=>navigate('/user/login')) }, [path])
  if (path === '/user/login') return <AuthPage mode="login" />
  if (path === '/user/register') return <AuthPage mode="register" />
  if (checking) return <div className="screen-loading"><Loading label="正在验证会话" /></div>
  const logout = async () => { try { await userApi.logout() } finally { navigate('/user/login') } }
  const orderMatch = path.match(/^\/user\/orders\/([^/]+)$/)
  return <AppShell path={path} onLogout={logout}>{orderMatch ? <UserOrderDetail orderNo={decodeURIComponent(orderMatch[1])}/> : path === '/user/redeem' ? <RedeemPage/> : path === '/user/orders' ? <UserOrdersPage/> : <UserDashboard openRedeem={()=>navigate('/user/redeem')}/>}</AppShell>
}

function AdminApp({ path }: { path: string }) {
  const hasLocalSession = sessionStorage.getItem('kiro-admin-session') === '1'
  useEffect(() => {
    if (path !== '/admin/login' && !hasLocalSession) navigate('/admin/login')
  }, [hasLocalSession, path])
  if (path === '/admin/login' || path === '/admin') return <AuthPage mode="login" admin />
  if (!hasLocalSession) return <div className="screen-loading"><Loading label="正在验证管理员会话" /></div>
  const logout = async () => { try { await adminApi.logout() } finally { sessionStorage.removeItem('kiro-admin-session'); navigate('/admin/login') } }
  return <AppShell admin path={path} onLogout={logout}>{path === '/admin/users' ? <AdminUsers/> : path === '/admin/orders' ? <AdminOrders/> : path === '/admin/queue' ? <AdminQueue/> : path === '/admin/audit' ? <AdminAudit/> : <AdminOverview/>}</AppShell>
}

export default function App() {
  const path = usePath()
  useEffect(() => { window.scrollTo({ top: 0, behavior: 'instant' }) }, [path])
  if (path === '/') { navigate('/user/login'); return null }
  return path.startsWith('/admin') ? <AdminApp path={path}/> : <UserApp path={path}/>
}
