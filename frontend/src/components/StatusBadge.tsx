import type { Status } from '../api'
import { isPending, label } from '../format'

export default function StatusBadge({ status }: { status: Status }) {
  return (
    <span className={`badge badge-${status}`}>
      {isPending(status) && <i className="dot" aria-hidden="true" />}
      {label(status)}
    </span>
  )
}
