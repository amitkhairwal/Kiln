import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ApiError, api } from '../api'
import LiveStats from '../components/LiveStats'
import StatusBadge from '../components/StatusBadge'
import { cpu, instanceUrl, isPending, label, memory, usd, when } from '../format'

export default function InstanceDetail() {
  const id = Number(useParams().id)
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const instance = useQuery({
    queryKey: ['instance', id],
    queryFn: () => api.instance(id),
    refetchInterval: (q) => (q.state.data && isPending(q.state.data.status) ? 2000 : 10_000),
    retry: false,
  })
  const plans = useQuery({ queryKey: ['plans'], queryFn: api.plans, staleTime: Infinity })
  const events = useQuery({
    queryKey: ['events', id],
    queryFn: () => api.events(id),
    // New events appear whenever the status changes, so follow the instance.
    refetchInterval: () => (instance.data && isPending(instance.data.status) ? 2000 : 10_000),
  })

  const act = useMutation({
    mutationFn: (action: 'start' | 'stop' | 'delete') =>
      action === 'delete' ? api.remove(id) : api.act(id, action),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['instance', id] })
      queryClient.invalidateQueries({ queryKey: ['events', id] })
      queryClient.invalidateQueries({ queryKey: ['instances'] })
    },
  })

  if (instance.isError) {
    const gone = instance.error instanceof ApiError && instance.error.status === 404
    return (
      <p className="error">
        {gone ? 'This instance does not exist, or was deleted.' : 'Could not load the instance.'}{' '}
        <Link to="/">Back to instances</Link>
      </p>
    )
  }
  if (!instance.data) return <p className="muted">Loading</p>

  const i = instance.data
  const plan = plans.data?.data.find((p) => p.id === i.plan_id)
  const actionError = act.error instanceof ApiError ? act.error.message : null

  return (
    <>
      <p><Link to="/">← Instances</Link></p>
      <header className="detail-head">
        <h1>{i.label}</h1>
        <StatusBadge status={i.status} />
        <span className="spacer" />
        {i.status === 'running' && <button onClick={() => act.mutate('stop')}>Stop</button>}
        {i.status === 'stopped' && <button onClick={() => act.mutate('start')}>Start</button>}
        {i.status !== 'deleting' && (
          <button
            className="danger"
            onClick={() => {
              if (window.confirm(`Delete ${i.label}? Its container is removed.`)) {
                act.mutate('delete', { onSuccess: () => navigate('/') })
              }
            }}
          >
            Delete
          </button>
        )}
      </header>
      {actionError && <p className="error" role="alert">{actionError}</p>}
      {i.failure_reason && <p className="error">It failed: {i.failure_reason}. You can delete it and try again.</p>}

      <dl className="facts card">
        <dt>Address</dt>
        <dd>
          {i.port ? <a href={instanceUrl(i.port)} target="_blank" rel="noreferrer">{instanceUrl(i.port)}</a> : <span className="muted">not running</span>}
        </dd>
        <dt>Plan</dt>
        <dd>
          {plan
            ? `${plan.label}: ${cpu(plan.cpu_millis)}, ${memory(plan.memory_mb)}, ${usd(plan.hourly_micro_usd)}/hr (at most ${usd(plan.monthly_cap_micro_usd)} a month)`
            : i.plan_id}
        </dd>
        <dt>Image</dt>
        <dd>{i.image}</dd>
        <dt>Created</dt>
        <dd>{when(i.created_at)}</dd>
      </dl>

      {i.status === 'running' && <LiveStats id={id} />}

      <section>
        <h2>History</h2>
        <ol className="events">
          {events.data?.data.map((e, n) => (
            <li key={n}>
              <span className="muted when">{when(e.created_at)}</span>
              <span>
                {e.from_status ? `${label(e.from_status)} → ` : ''}
                <strong>{label(e.to_status)}</strong>
                {e.detail && <span className="muted">, {e.detail}</span>}
              </span>
            </li>
          ))}
        </ol>
      </section>
    </>
  )
}
