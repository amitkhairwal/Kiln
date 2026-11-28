import type { Instance, Plan, Status } from './api'

/** Prices are whole micro-dollars on the server (1_000_000 = $1). */
export function usd(micro: number): string {
  return '$' + String(parseFloat((micro / 1_000_000).toFixed(4)))
}

export function cpu(millis: number): string {
  return `${millis / 1000} vCPU`
}

export function memory(mb: number): string {
  return mb >= 1024 ? `${mb / 1024} GB` : `${mb} MB`
}

export function describePlan(p: Plan): string {
  return `${p.label}: ${cpu(p.cpu_millis)}, ${memory(p.memory_mb)}, ${usd(p.hourly_micro_usd)}/hr`
}

/** Statuses where the worker still has something to do, so the screen should keep refreshing. */
const PENDING: Status[] = ['provisioning', 'booting', 'shutting_down', 'deleting']

export function isPending(status: Status): boolean {
  return PENDING.includes(status)
}

export function anyPending(instances: Instance[] | undefined): boolean {
  return instances?.some((i) => isPending(i.status)) ?? false
}

export function label(status: Status): string {
  return status.replace('_', ' ')
}

export function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

/** Where to open a running instance. Uses the page's own host, so it also works on a server. */
export function instanceUrl(port: number): string {
  return `http://${window.location.hostname}:${port}`
}

/** 9000 -> "2h 30m". Short runs show minutes or seconds so they do not read as zero. */
export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds}s`
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  if (hours === 0) return `${minutes}m`
  return minutes === 0 ? `${hours}h` : `${hours}h ${minutes}m`
}

/** Where the stats socket for an instance lives, on the same host and scheme as the page. */
export function statsUrl(id: number, loc: Pick<Location, 'protocol' | 'host'> = window.location): string {
  return `${loc.protocol === 'https:' ? 'wss' : 'ws'}://${loc.host}/api/instances/${id}/stats`
}

/** Points for an SVG polyline, newest on the right. The scale is fixed 0 to max, not the data. */
export function sparkline(values: number[], width: number, height: number, max = 100, slots = values.length): string {
  const step = slots > 1 ? width / (slots - 1) : 0
  const offset = slots - values.length // a short history sits against the right edge
  return values
    .map((v, n) => `${((n + offset) * step).toFixed(1)},${(height - (Math.min(v, max) / max) * height).toFixed(1)}`)
    .join(' ')
}
