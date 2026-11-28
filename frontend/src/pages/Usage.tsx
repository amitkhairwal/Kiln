import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { duration, usd } from '../format'

// Billing months are UTC, so the default is the current UTC month, not the local one.
const thisMonth = () => new Date().toISOString().slice(0, 7)

export default function Usage() {
  const [month, setMonth] = useState(thisMonth)
  const valid = /^\d{4}-(0[1-9]|1[0-2])$/.test(month) // the field is empty while being edited

  const usage = useQuery({
    queryKey: ['usage', month],
    queryFn: () => api.usage(month),
    enabled: valid,
    refetchInterval: 30_000,
  })

  return (
    <>
      <h1>Usage</h1>
      <label className="month">
        Month
        <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
      </label>

      {usage.isError && <p className="error">Could not load usage.</p>}
      {usage.data && (
        <>
          <p className="total">
            <strong>{usd(usage.data.total_micro_usd)}</strong>
            <span className="muted">{month === thisMonth() ? 'so far this month' : 'for the month'}</span>
          </p>

          {usage.data.instances.length === 0 ? (
            <p className="muted empty">
              Nothing ran in this month. <Link to="/">Launch an instance</Link>
            </p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Instance</th>
                  <th>Plan</th>
                  <th className="num">Running</th>
                  <th className="num">Billed hours</th>
                  <th className="num">Amount</th>
                </tr>
              </thead>
              <tbody>
                {usage.data.instances.map((line) => (
                  <tr key={line.instance_id}>
                    <td>{line.label}</td>
                    <td>{line.plan_id}</td>
                    <td className="num">{duration(line.running_seconds)}</td>
                    <td className="num">{line.billable_hours}</td>
                    <td className="num">
                      {usd(line.amount_micro_usd)}
                      {line.capped && <span className="tag">monthly cap</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}

      <p className="muted rules">
        Only time an instance spends running is billed. Its running time for the month is rounded up
        to whole hours, then limited to the plan's monthly cap. Months are calendar months in UTC.
      </p>
    </>
  )
}
