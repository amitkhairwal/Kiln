export type Status =
  | 'provisioning'
  | 'booting'
  | 'running'
  | 'shutting_down'
  | 'stopped'
  | 'deleting'
  | 'deleted'
  | 'failed'

export interface Plan {
  id: string
  label: string
  cpu_millis: number
  memory_mb: number
  hourly_micro_usd: number
  monthly_cap_micro_usd: number
}

export interface Instance {
  id: number
  label: string
  plan_id: string
  image: string
  status: Status
  failure_reason: string | null
  port: number | null
  created_at: string
}

export interface InstanceEvent {
  from_status: Status | null
  to_status: Status
  detail: string | null
  created_at: string
}

export interface ApiKey {
  id: number
  name: string
  prefix: string
}

export interface ApiKeyCreated extends ApiKey {
  key: string
}

export interface UsageLine {
  instance_id: number
  label: string
  plan_id: string
  running_seconds: number
  billable_hours: number
  amount_micro_usd: number
  capped: boolean
}

export interface Usage {
  month: string
  instances: UsageLine[]
  total_micro_usd: number
}

export interface StatsSample {
  at: string
  running: boolean
  cpu_percent?: number
  memory_bytes?: number
  memory_limit_bytes?: number
}

export interface Page<T> {
  data: T[]
  page: number
  pages: number
  results: number
}

export interface NewInstance {
  label: string
  plan_id: string
  image: 'nginx' | 'whoami'
}

interface FieldError {
  reason: string
  field?: string
}

export class ApiError extends Error {
  status: number
  errors: FieldError[]

  constructor(status: number, errors: FieldError[]) {
    super(errors.map((e) => e.reason).join('; '))
    this.status = status
    this.errors = errors
  }

  /** The message for one form field, if the server named it. */
  forField(field: string): string | undefined {
    return this.errors.find((e) => e.field === field)?.reason
  }
}

let token: string | null = null
let onUnauthorized: () => void = () => {}

export function setToken(value: string | null) {
  token = value
}

export const getToken = () => token

/** Called when the server rejects the token, so the app can send the user back to the login. */
export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler
}

interface Options {
  method?: string
  body?: unknown
  headers?: Record<string, string>
}

async function request<T>(path: string, { method = 'GET', body, headers = {} }: Options = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...headers,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (res.status === 204) return undefined as T

  const text = await res.text()
  const json = text ? JSON.parse(text) : null
  if (!res.ok) {
    if (res.status === 401 && token) onUnauthorized()
    throw new ApiError(res.status, json?.errors ?? [{ reason: `Request failed (${res.status})` }])
  }
  return json as T
}

export const api = {
  signup: (email: string, password: string) =>
    request<{ id: number; email: string }>('/auth/signup', { method: 'POST', body: { email, password } }),
  login: (email: string, password: string) =>
    request<{ access_token: string }>('/auth/login', { method: 'POST', body: { email, password } }),
  me: () => request<{ id: number; email: string }>('/me'),

  plans: () => request<Page<Plan>>('/plans?page_size=100'),

  instances: () => request<Page<Instance>>('/instances?page_size=100'),
  instance: (id: number) => request<Instance>(`/instances/${id}`),
  events: (id: number) => request<Page<InstanceEvent>>(`/instances/${id}/events?page_size=100`),
  createInstance: (body: NewInstance, idempotencyKey: string) =>
    request<Instance>('/instances', {
      method: 'POST',
      body,
      headers: { 'Idempotency-Key': idempotencyKey },
    }),
  act: (id: number, action: 'start' | 'stop') =>
    request<Instance>(`/instances/${id}/${action}`, { method: 'POST' }),
  remove: (id: number) => request<Instance>(`/instances/${id}`, { method: 'DELETE' }),

  usage: (month: string) => request<Usage>(`/usage?month=${month}`),

  keys: () => request<Page<ApiKey>>('/api-keys?page_size=100'),
  createKey: (name: string) => request<ApiKeyCreated>('/api-keys', { method: 'POST', body: { name } }),
  deleteKey: (id: number) => request<void>(`/api-keys/${id}`, { method: 'DELETE' }),
}
