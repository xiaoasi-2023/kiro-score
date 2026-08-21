export interface ApiEnvelope<T> {
  code: string
  message: string
  data: T
}

export class ApiError extends Error {
  code: string
  status: number

  constructor(message: string, code = 'INTERNAL_ERROR', status = 500) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
  }
}

export interface Overview {
  points: { available: number; frozen: number }
  inventory: {
    upstreamStock?: number
    upstreamRedeemable?: number
    reserved: number
    available: number
    snapshotAt?: string | null
    stale?: boolean
  }
  queue: { paused: boolean; pendingOrders: number; pauseReason?: string }
  maxRedeemQuantity: number
}

export interface RedemptionOrder {
  id?: number
  orderNo: string
  username?: string
  userId?: number
  requestedQuantity: number
  deliveredQuantity: number
  frozenPoints?: number
  chargedPoints?: number
  status: string
  queuePosition?: number | null
  ordersAhead?: number
  failureCode?: string | null
  failureMessage?: string | null
  upstreamTransactionId?: string | null
  createdAt?: string
  updatedAt?: string
  completedAt?: string | null
}

export interface UserRecord {
  id: number
  username: string
  email?: string | null
  role?: string
  status: string
  availableBalance?: number
  frozenBalance?: number
  points?: { available: number; frozen: number }
  createdAt?: string
  lastLoginAt?: string | null
}

export interface DeliveredAccount {
  id?: number
  account?: string
  email?: string
  username?: string
  password?: string
  accountIndex?: number
  [key: string]: unknown
}

type RequestOptions = RequestInit & { timeout?: number }

function camelize(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(camelize)
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([key, item]) => [
        key.replace(/_([a-z])/g, (_, char: string) => char.toUpperCase()),
        camelize(item),
      ]),
    )
  }
  return value
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const controller = new AbortController()
  const timeoutId = window.setTimeout(() => controller.abort(), options.timeout ?? 15000)
  const headers = new Headers(options.headers)
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  headers.set('Accept', 'application/json')

  try {
    const response = await fetch(path, {
      ...options,
      headers,
      credentials: 'include',
      signal: controller.signal,
    })
    const payload = await response.json().catch(() => null) as ApiEnvelope<unknown> | null
    if (!response.ok || (payload && payload.code && !['OK', 'SUCCESS', 'REDEMPTION_QUEUED'].includes(payload.code))) {
      throw new ApiError(payload?.message || `请求失败（${response.status}）`, payload?.code, response.status)
    }
    return camelize(payload?.data ?? payload) as T
  } catch (error) {
    if (error instanceof ApiError) throw error
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiError('请求超时，请稍后重试', 'REQUEST_TIMEOUT', 408)
    }
    throw new ApiError(error instanceof Error ? error.message : '网络连接失败', 'NETWORK_ERROR', 0)
  } finally {
    window.clearTimeout(timeoutId)
  }
}

function asList<T>(data: unknown): T[] {
  if (Array.isArray(data)) return data as T[]
  if (!data || typeof data !== 'object') return []
  const record = data as Record<string, unknown>
  for (const key of ['items', 'list', 'records', 'orders', 'users', 'logs', 'entries', 'accounts']) {
    if (Array.isArray(record[key])) return record[key] as T[]
  }
  return []
}

export const userApi = {
  session: () => request<{ user: UserRecord } | UserRecord>('/user-api/auth/session'),
  login: (username: string, password: string) => request<{ user?: UserRecord }>('/user-api/auth/login', {
    method: 'POST', body: JSON.stringify({ username, password }),
  }),
  register: (username: string, password: string) => request<{ user?: UserRecord }>('/user-api/auth/register', {
    method: 'POST', body: JSON.stringify({ username, password }),
  }),
  logout: () => request<void>('/user-api/auth/logout', { method: 'POST' }),
  overview: () => request<Overview>('/user-api/overview'),
  orders: async () => asList<RedemptionOrder>(await request<unknown>('/user-api/redemptions')),
  order: (orderNo: string) => request<RedemptionOrder>(`/user-api/redemptions/${encodeURIComponent(orderNo)}`),
  queue: (orderNo: string) => request<Partial<RedemptionOrder>>(`/user-api/redemptions/${encodeURIComponent(orderNo)}/queue`),
  redeem: (quantity: number, idempotencyKey: string) => request<RedemptionOrder>('/user-api/redemptions', {
    method: 'POST',
    body: JSON.stringify({ quantity }),
    headers: { 'Idempotency-Key': idempotencyKey },
  }),
  cancel: (orderNo: string) => request<RedemptionOrder>(`/user-api/redemptions/${encodeURIComponent(orderNo)}/cancel`, { method: 'POST' }),
  accounts: async (orderNo: string) => asList<DeliveredAccount>(await request<unknown>(`/user-api/redemptions/${encodeURIComponent(orderNo)}/accounts`)),
  downloadUrl: (orderNo: string) => `/user-api/redemptions/${encodeURIComponent(orderNo)}/download`,
}

export const adminApi = {
  login: (username: string, password: string) => request<{ user?: UserRecord }>('/admin-api/auth/login', {
    method: 'POST', body: JSON.stringify({ username, password }),
  }),
  logout: () => request<void>('/admin-api/auth/logout', { method: 'POST' }),
  overview: () => request<Record<string, unknown>>('/admin-api/overview'),
  users: async (query = '') => asList<UserRecord>(await request<unknown>(`/admin-api/users${query ? `?q=${encodeURIComponent(query)}` : ''}`)),
  user: (userId: number) => request<UserRecord>(`/admin-api/users/${userId}`),
  adjustPoints: (userId: number, operation: 'add' | 'deduct', points: number, remark: string) => request<unknown>(`/admin-api/users/${userId}/points`, {
    method: 'POST', body: JSON.stringify({ operation, points, remark }),
  }),
  setUserStatus: (userId: number, status: 'active' | 'disabled') => request<unknown>(`/admin-api/users/${userId}/status`, {
    method: 'POST', body: JSON.stringify({ status }),
  }),
  orders: async (status = '') => asList<RedemptionOrder>(await request<unknown>(`/admin-api/redemptions${status ? `?status=${encodeURIComponent(status)}` : ''}`)),
  order: (orderNo: string) => request<RedemptionOrder>(`/admin-api/redemptions/${encodeURIComponent(orderNo)}`),
  resolve: (orderNo: string, outcome: 'success' | 'partial_success' | 'failed', deliveredQuantity: number, upstreamTransactionId: string, remark: string) => request<unknown>(`/admin-api/redemptions/${encodeURIComponent(orderNo)}/resolve`, {
    method: 'POST', body: JSON.stringify({ outcome, delivered_quantity: deliveredQuantity, upstream_transaction_id: upstreamTransactionId || null, remark, confirm: 'CONFIRM' }),
  }),
  queue: () => request<Record<string, unknown>>('/admin-api/queue'),
  pauseQueue: (reason: string) => request<unknown>('/admin-api/queue/pause', { method: 'POST', body: JSON.stringify({ reason }) }),
  resumeQueue: (remark: string) => request<unknown>('/admin-api/queue/resume', { method: 'POST', body: JSON.stringify({ remark }) }),
  refreshUpstream: () => request<Record<string, unknown>>('/admin-api/upstream/refresh', { method: 'POST', timeout: 30000 }),
  ledger: async () => asList<Record<string, unknown>>(await request<unknown>('/admin-api/point-ledger')),
  auditLogs: async () => asList<Record<string, unknown>>(await request<unknown>('/admin-api/audit-logs')),
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return error instanceof Error ? error.message : '发生未知错误'
}
