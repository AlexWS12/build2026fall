import type { PreviewReply } from '../api/types'
import styles from './PreviewBar.module.css'
import { formatAt } from './timeline'

/**
 * A cut or keep waiting for a go-ahead (F-44). The player and the timeline already show the
 * result; this says how much it removes and lets a person apply or discard it. When the
 * timeline moved on and the edit no longer applies, or when it couldn't be read at all
 * (`error`), only Discard is left.
 *
 * A generated look (F-65) is one too, but the player can't draw a look: the server rendered
 * the start of the video with it, which plays here. Apply writes it to the timeline (undo takes
 * it back) and the export draws it.
 */
export function PreviewBar({
  pending,
  error = null,
  busy,
  onAccept,
  onReject,
}: {
  pending: PreviewReply | null
  /** Reading the waiting edit failed: it can't be shown or applied, only discarded. */
  error?: string | null
  /** True while accepting or rejecting is in flight. */
  busy: boolean
  onAccept: () => void
  onReject: () => void
}) {
  const problem = pending
    ? pending.problem
    : `Couldn't read the waiting preview${error ? `: ${error}` : ''}.`
  const preview = pending?.preview
  const look = problem ? null : (pending?.look ?? null)
  const removed = preview ? preview.duration_before - preview.duration_after : 0
  return (
    <div className={styles.bar} role="group" aria-label="Preview of the proposed edit">
      <p className={styles.summary}>
        {problem || !preview ? (
          <span role="alert">{problem} It can only be discarded.</span>
        ) : look ? (
          <>
            <strong>Previewing a generated look: nothing is applied yet.</strong>{' '}
            <span>
              &ldquo;{look.description}&rdquo;, the first seconds with your masks. Apply adds it
              to the timeline; the export draws it.
            </span>
          </>
        ) : (
          <>
            <strong>Previewing: nothing is applied yet.</strong>{' '}
            <span className={styles.numbers}>
              {formatAt(preview.duration_before)} → {formatAt(preview.duration_after)}
              {removed > 0 && ` (${formatAt(removed)} removed)`}
            </span>
          </>
        )}
      </p>
      {look && (
        <video
          className={styles.look}
          src={look.url}
          aria-label={`Preview of the look: ${look.description}`}
          controls
          muted
          loop
          autoPlay
          playsInline
        />
      )}
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.apply}
          disabled={busy || !!problem}
          onClick={onAccept}
        >
          Apply
        </button>
        <button type="button" className={styles.discard} disabled={busy} onClick={onReject}>
          Discard
        </button>
      </div>
    </div>
  )
}
