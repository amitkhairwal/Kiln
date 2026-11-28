import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, api, type NewInstance } from '../api'
import StatusBadge from '../components/StatusBadge'
import { anyPending, describePlan, instanceUrl, when } from '../format'

function CreateForm() {
  const queryClient = useQueryClient()
  const plans = useQuery({ queryKey: ['plans'], queryFn: api.plans, staleTime: Infinity })
  const [label, setLabel] = useState('')
  const [planId, setPlanId] = useState('')
  const [image, setImage] = useState<NewInstance['image']>('nginx')

  // One key per attempt. If the request is retried (double click, flaky network) the server sees
  // the same key and returns the first answer instead of making a second instance. It changes
  // only after the instance was really created.
  const idempotencyKey = useRef(crypto.randomUUID())

  const create = useMutation({
    mutationFn: () =>
      api.createInstance(
        { label, plan_id: planId || plans.data!.data[0].id, image },
        idempotencyKey.current,
      ),
    onSuccess: () => {
      idempotencyKey.current = crypto.randomUUID()
      setLabel('')
      return queryClient.invalidateQueries({ queryKey: ['instances'] })
    },
  })

  const error = create.error instanceof ApiError ? create.error : null

  function submit(e: FormEvent) {
    e.preventDefault()
    create.mutate()
  }

  return (
    <form onSubmit={submit} className="card create">
      <h2>New instance</h2>
      <div className="row">
        <label>
          Label
          <input
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]{2,31}"
            title="3 to 32 letters, digits, dashes or underscores"
            placeholder="web-1"
            required
          />
          {error?.forField('label') && <span className="field-error">{error.forField('label')}</span>}
        </label>
        <label>
          Plan
          <select value={planId} onChange={(e) => setPlanId(e.target.value)} disabled={!plans.data}>
            {plans.data?.data.map((p) => (
              <option key={p.id} value={p.id}>{describePlan(p)}</option>
            ))}
          </select>
          {error?.forField('plan_id') && <span className="field-error">{error.forField('plan_id')}</span>}
        </label>
        <label>
          Image
          <select value={image} onChange={(e) => setImage(e.target.value as NewInstance['image'])}>
            <option value="nginx">nginx</option>
            <option value="whoami">whoami</option>
          </select>
        </label>
        <button className="primary" disabled={create.isPending || !plans.data}>
          {create.isPending ? 'Launching' : 'Launch'}
        </button>
      </div>
      {error && !error.forField('label') && !error.forField('plan_id') && (
        <p className="error" role="alert">{error.message}</p>
      )}
    </form>
  )
}

export default function Instances() {
  const queryClient = useQueryClient()
  const list = useQuery({
    queryKey: ['instances'],
    queryFn: api.instances,
    // The worker finishes things in a second or two, so look often while something is moving.
    refetchInterval: (q) => (anyPending(q.state.data?.data) ? 2000 : 10_000),
  })

  const act = useMutation({
    mutationFn: ({ id, action }: { id: number; action: 'start' | 'stop' | 'delete' }) =>
      action === 'delete' ? api.remove(id) : api.act(id, action),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['instances'] }),
  })

  const instances = list.data?.data ?? []
  const actionError = act.error instanceof ApiError ? act.error.message : null

  return (
    <>
      <CreateForm />

      <section>
        <h2>Instances</h2>
        {actionError && <p className="error" role="alert">{actionError}</p>}
        {list.isPending && <p className="muted">Loading</p>}
        {list.isError && <p className="error">Could not load instances.</p>}
        {list.isSuccess && instances.length === 0 && (
          <p className="muted empty">Nothing running yet. Launch your first instance above.</p>
        )}
        {instances.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Label</th>
                <th>Status</th>
                <th>Plan</th>
                <th>Address</th>
                <th>Created</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {instances.map((i) => (
                <tr key={i.id}>
                  <td><Link to={`/instances/${i.id}`}>{i.label}</Link></td>
                  <td><StatusBadge status={i.status} /></td>
                  <td>{i.plan_id}</td>
                  <td>
                    {i.port ? (
                      <a href={instanceUrl(i.port)} target="_blank" rel="noreferrer">:{i.port}</a>
                    ) : (
                      <span className="muted">none</span>
                    )}
                  </td>
                  <td className="muted">{when(i.created_at)}</td>
                  <td className="actions">
                    {i.status === 'running' && (
                      <button onClick={() => act.mutate({ id: i.id, action: 'stop' })}>Stop</button>
                    )}
                    {i.status === 'stopped' && (
                      <button onClick={() => act.mutate({ id: i.id, action: 'start' })}>Start</button>
                    )}
                    {i.status !== 'deleting' && (
                      <button
                        className="danger"
                        onClick={() => {
                          if (window.confirm(`Delete ${i.label}? Its container is removed.`)) {
                            act.mutate({ id: i.id, action: 'delete' })
                          }
                        }}
                      >
                        Delete
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  )
}
