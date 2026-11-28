import { HISTORY, useStats } from '../useStats'
import { sparkline } from '../format'

const MB = 1024 * 1024
const W = 360
const H = 64

export default function LiveStats({ id }: { id: number }) {
  const { samples, link } = useStats(id, true)
  const last = samples.at(-1)
  const cpu = samples.flatMap((s) => (s.running && s.cpu_percent !== undefined ? [s.cpu_percent] : []))

  return (
    <section>
      <h2>
        Live <span className="muted live-state">{link === 'live' ? '' : link === 'connecting' ? 'connecting' : 'reconnecting'}</span>
      </h2>
      <div className="card stats">
        {!last?.running ? (
          <p className="muted">{last ? 'Not running, so there is nothing to measure.' : 'Waiting for the first sample.'}</p>
        ) : (
          <>
            <div className="stat">
              <span className="muted">CPU</span>
              <strong>{last.cpu_percent?.toFixed(0)}%</strong>
              <span className="muted">of its limit</span>
            </div>
            <svg viewBox={`0 0 ${W} ${H}`} className="spark" role="img" aria-label="CPU over the last two minutes">
              <polyline points={sparkline(cpu, W, H, 100, HISTORY)} />
            </svg>
            <div className="stat">
              <span className="muted">Memory</span>
              <strong>{((last.memory_bytes ?? 0) / MB).toFixed(0)} MB</strong>
              <span className="muted">of {((last.memory_limit_bytes ?? 0) / MB).toFixed(0)} MB</span>
            </div>
            <progress max={last.memory_limit_bytes} value={last.memory_bytes} aria-label="Memory used" />
          </>
        )}
      </div>
    </section>
  )
}
