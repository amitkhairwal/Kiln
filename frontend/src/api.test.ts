import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, setToken, setUnauthorizedHandler } from './api'

function respond(status: number, body?: unknown) {
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(body === undefined ? null : JSON.stringify(body), { status }),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
  setToken(null)
  setUnauthorizedHandler(() => {})
})

describe('api client', () => {
  it('turns the errors body into an ApiError that knows its fields', async () => {
    respond(409, { errors: [{ reason: 'You already have an instance with this label', field: 'label' }] })

    const err = await api.signup('a@b.co', 'password1').catch((e) => e)

    expect(err).toBeInstanceOf(ApiError)
    expect(err.status).toBe(409)
    expect(err.forField('label')).toBe('You already have an instance with this label')
    expect(err.forField('plan_id')).toBeUndefined()
  })

  it('sends the token and the idempotency key', async () => {
    const fetchMock = respond(202, { id: 1 })
    setToken('abc')

    await api.createInstance({ label: 'web-1', plan_id: 'kiln-nano', image: 'nginx' }, 'key-1')

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/instances')
    expect(init.headers.Authorization).toBe('Bearer abc')
    expect(init.headers['Idempotency-Key']).toBe('key-1')
  })

  it('treats 204 as success with no body', async () => {
    respond(204)
    await expect(api.deleteKey(3)).resolves.toBeUndefined()
  })

  it('signs the user out when the server rejects their token', async () => {
    respond(401, { errors: [{ reason: 'Invalid or missing credentials' }] })
    const onUnauthorized = vi.fn()
    setUnauthorizedHandler(onUnauthorized)
    setToken('expired')

    await api.me().catch(() => {})

    expect(onUnauthorized).toHaveBeenCalledOnce()
  })

  it('does not treat a failed login as a lost session', async () => {
    respond(401, { errors: [{ reason: 'Incorrect email or password' }] })
    const onUnauthorized = vi.fn()
    setUnauthorizedHandler(onUnauthorized)

    await api.login('a@b.co', 'wrong password').catch(() => {})

    expect(onUnauthorized).not.toHaveBeenCalled()
  })
})
