import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { ApiError, api, type ApiKeyCreated } from '../api'

export default function Keys() {
  const queryClient = useQueryClient()
  const keys = useQuery({ queryKey: ['keys'], queryFn: api.keys })
  const [name, setName] = useState('')
  // The server only returns the key once, so it is held here until the user dismisses it.
  const [fresh, setFresh] = useState<ApiKeyCreated | null>(null)
  const [copied, setCopied] = useState(false)

  const create = useMutation({
    mutationFn: () => api.createKey(name),
    onSuccess: (key) => {
      setFresh(key)
      setCopied(false)
      setName('')
      return queryClient.invalidateQueries({ queryKey: ['keys'] })
    },
  })
  const remove = useMutation({
    mutationFn: api.deleteKey,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['keys'] }),
  })

  function submit(e: FormEvent) {
    e.preventDefault()
    create.mutate()
  }

  async function copy() {
    if (!fresh) return
    try {
      await navigator.clipboard.writeText(fresh.key)
      setCopied(true)
    } catch {
      // Clipboard access can be blocked. The key is on screen to select by hand.
    }
  }

  const error = create.error instanceof ApiError ? create.error : null

  return (
    <>
      <h1>API keys</h1>
      <p className="muted">
        Send a key as <code>Authorization: Bearer kn_…</code> to use the API from scripts.
      </p>

      {fresh && (
        <div className="card notice">
          <p><strong>Copy this key now.</strong> It is not shown again.</p>
          <code className="secret">{fresh.key}</code>
          <div className="row">
            <button onClick={copy}>{copied ? 'Copied' : 'Copy'}</button>
            <button className="link" onClick={() => setFresh(null)}>I have saved it</button>
          </div>
        </div>
      )}

      <form onSubmit={submit} className="card row">
        <label>
          Name
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={64} placeholder="laptop" required />
        </label>
        <button className="primary" disabled={create.isPending}>Create key</button>
        {error && <p className="error" role="alert">{error.message}</p>}
      </form>

      <table>
        <thead>
          <tr><th>Name</th><th>Starts with</th><th /></tr>
        </thead>
        <tbody>
          {keys.data?.data.map((k) => (
            <tr key={k.id}>
              <td>{k.name}</td>
              <td><code>{k.prefix}…</code></td>
              <td className="actions">
                <button
                  className="danger"
                  onClick={() => {
                    if (window.confirm(`Delete the key "${k.name}"? Anything using it stops working.`)) {
                      remove.mutate(k.id)
                    }
                  }}
                >
                  Delete
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {keys.isSuccess && keys.data.data.length === 0 && <p className="muted empty">No keys yet.</p>}
    </>
  )
}
