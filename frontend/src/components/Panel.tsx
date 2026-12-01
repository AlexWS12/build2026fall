import { useId, type ReactNode } from 'react'
import styles from './Panel.module.css'

/** A titled region of the editor. Tests find it with `getByRole('region', { name: title })`. */
export function Panel({
  title,
  actions,
  badge,
  collapsed = false,
  onToggle,
  className,
  children,
}: {
  title: string
  /** Controls shown at the right of the title bar. */
  actions?: ReactNode
  /** A short status next to the title ("4 to check"), still shown while collapsed. */
  badge?: ReactNode
  /** Only the title bar shows. Needs `onToggle`, which makes the title a button. */
  collapsed?: boolean
  onToggle?: () => void
  className?: string
  /** Nothing (null, false) means a title bar alone, with no body. */
  children?: ReactNode
}) {
  const headingId = useId()
  const bodyId = useId()
  const hasBody = children !== null && children !== undefined && children !== false
  const open = hasBody && !collapsed
  return (
    <section
      aria-labelledby={headingId}
      className={[styles.panel, open ? null : styles.closed, className].filter(Boolean).join(' ')}
    >
      <div className={styles.bar}>
        <span className={styles.heading}>
          <h2 id={headingId} className={styles.title}>
            {onToggle && hasBody ? (
              <button
                type="button"
                className={styles.toggle}
                aria-expanded={open}
                aria-controls={bodyId}
                onClick={onToggle}
              >
                <svg className={styles.chevron} width="12" height="12" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="m9 6 6 6-6 6" />
                </svg>
                {title}
              </button>
            ) : (
              title
            )}
          </h2>
          {badge}
        </span>
        {actions}
      </div>
      {open && (
        <div id={bodyId} className={styles.body}>
          {children}
        </div>
      )}
    </section>
  )
}
