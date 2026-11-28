import { describe, expect, it } from 'vitest'
import type { Instance, Status } from './api'
import { anyPending, cpu, duration, memory, sparkline, statsUrl, usd } from './format'

function instance(status: Status): Instance {
  return { id: 1, label: 'web', plan_id: 'kiln-nano', image: 'nginx', status, failure_reason: null, port: null, created_at: '' }
}

describe('prices', () => {
  it('shows micro-dollars as dollars without trailing zeros', () => {
    expect(usd(7_500)).toBe('$0.0075')
    expect(usd(15_000)).toBe('$0.015')
    expect(usd(5_000_000)).toBe('$5')
  })

  it('describes cpu and memory', () => {
    expect(cpu(500)).toBe('0.5 vCPU')
    expect(cpu(2000)).toBe('2 vCPU')
    expect(memory(256)).toBe('256 MB')
    expect(memory(1024)).toBe('1 GB')
  })
})

describe('anyPending', () => {
  it('is true while the worker still has something to do', () => {
    for (const status of ['provisioning', 'booting', 'shutting_down', 'deleting'] as const) {
      expect(anyPending([instance('running'), instance(status)])).toBe(true)
    }
  })

  it('is false once everything has settled', () => {
    expect(anyPending([instance('running'), instance('stopped'), instance('failed')])).toBe(false)
    expect(anyPending([])).toBe(false)
    expect(anyPending(undefined)).toBe(false)
  })
})

describe('duration', () => {
  it('reads naturally at each size', () => {
    expect(duration(45)).toBe('45s')
    expect(duration(90)).toBe('1m')
    expect(duration(3600)).toBe('1h')
    expect(duration(9000)).toBe('2h 30m')
  })
})

describe('statsUrl', () => {
  it('follows the page: ws on http, wss on https', () => {
    expect(statsUrl(4, { protocol: 'http:', host: 'localhost:8080' })).toBe('ws://localhost:8080/api/instances/4/stats')
    expect(statsUrl(4, { protocol: 'https:', host: 'kiln.example.com' })).toBe('wss://kiln.example.com/api/instances/4/stats')
  })
})

describe('sparkline', () => {
  it('puts 0 at the bottom and the max at the top', () => {
    expect(sparkline([0, 100], 100, 40)).toBe('0.0,40.0 100.0,0.0')
  })

  it('does not rescale to the data, so a quiet instance looks quiet', () => {
    expect(sparkline([5, 5], 100, 100)).toBe('0.0,95.0 100.0,95.0')
  })

  it('clamps a sample over the max', () => {
    expect(sparkline([250], 100, 40)).toBe('0.0,0.0')
  })

  it('keeps a short history against the right edge', () => {
    expect(sparkline([50, 50], 100, 10, 100, 5)).toBe('75.0,5.0 100.0,5.0')
  })
})
