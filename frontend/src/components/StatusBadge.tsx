import { useEffect, useState } from 'react'
import type { ApiClient } from '../api'
import styles from './StatusBadge.module.css'

const HEALTH_EVERY_MS = 10_000

type Status = { kind: 'checking' } | { kind: 'ok'; text: string } | { kind: 'down' }

/** Shows whether the backend answers `/api/health`, and which model backend it runs. */
export function StatusBadge({ api }: { api: ApiClient }) {
  const [status, setStatus] = useState<Status>({ kind: 'checking' })

  useEffect(() => {
    let active = true
    const check = () =>
      api.health().then(
        (health) => active && setStatus({ kind: 'ok', text: `${health.status} (${health.backend})` }),
        () => active && setStatus({ kind: 'down' }),
      )
    check()
    // Check again now and then, so the badge turns red if the backend stops mid-session.
    const timer = setInterval(check, HEALTH_EVERY_MS)
    return () => {
      active = false
      clearInterval(timer)
    }
  }, [api])

  const text =
    status.kind === 'checking'
      ? 'Backend: checking…'
      : status.kind === 'ok'
        ? `Backend: ${status.text}`
        : 'Backend: unreachable'

  return (
    <span
      role="status"
      title={text}
      className={status.kind === 'checking' ? styles.badge : `${styles.badge} ${styles[status.kind]}`}
    >
      {/* On narrow windows only the dot shows while the backend answers (bug C); the words stay
          for screen readers and in the tooltip, and "unreachable" always shows. */}
      <span className={styles.text}>{text}</span>
    </span>
  )
}
