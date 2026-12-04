import { useEffect, useMemo, useRef, useState } from 'react'
import type { HistoryReply, Track } from '../api/types'
import type { ExportState } from '../state/session'
import { HistoryMenu } from './HistoryMenu'
import styles from './Toolbar.module.css'
import { formatTime, namedIssue, trackNames } from './timeline'

/** Undo, redo, history and export for the open project, and what the last export produced. */
export function Toolbar({
  canUndo,
  canRedo,
  canExport,
  canBurnCaptions = false,
  exporting,
  exported,
  history,
  tracks = [],
  onUndo,
  onRedo,
  onExport,
}: {
  history: HistoryReply
  /** The project's tracks, to name them ("face 3") in the export's spots to check. */
  tracks?: Track[]
  canUndo: boolean
  canRedo: boolean
  canExport: boolean
  /** The video has a transcript, so the export can draw its captions in (F-61). */
  canBurnCaptions?: boolean
  exporting: boolean
  exported: ExportState
  onUndo: () => void
  onRedo: () => void
  /** `burnCaptions`: draw the captions into the picture (off unless the box is ticked). */
  onExport: (burnCaptions: boolean) => void
}) {
  const [burn, setBurn] = useState(false)
  const undoButton = useRef<HTMLButtonElement>(null)
  const redoButton = useRef<HTMLButtonElement>(null)
  // Pressing Undo or Redo keeps the history list open, to watch it change. Export closes it.
  const keepHistoryOpen = useMemo(() => [undoButton, redoButton], [])
  return (
    <div className={styles.toolbar} role="toolbar" aria-label="Project actions">
      <ExportResult exported={exported} tracks={tracks} />
      <button
        ref={undoButton}
        type="button"
        className={styles.icon}
        aria-label="Undo"
        title="Undo the last request"
        disabled={!canUndo}
        onClick={onUndo}
      >
        <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M9 14 4 9l5-5" />
          <path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11" />
        </svg>
      </button>
      <button
        ref={redoButton}
        type="button"
        className={styles.icon}
        aria-label="Redo"
        title="Redo"
        disabled={!canRedo}
        onClick={onRedo}
      >
        <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
          <path d="m15 14 5-5-5-5" />
          <path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13" />
        </svg>
      </button>
      <HistoryMenu
        history={history}
        canUndo={canUndo}
        canRedo={canRedo}
        keepOpen={keepHistoryOpen}
        buttonClassName={styles.icon}
      />
      <label
        className={styles.option}
        title={
          canBurnCaptions
            ? 'Draw the captions into the exported video'
            : 'Transcribe the video first to burn in its captions'
        }
      >
        <input
          type="checkbox"
          checked={burn && canBurnCaptions}
          disabled={!canBurnCaptions || exporting}
          onChange={(event) => setBurn(event.target.checked)}
        />
        Burn in captions
      </label>
      <button
        type="button"
        className={styles.primary}
        disabled={!canExport}
        onClick={() => onExport(burn && canBurnCaptions)}
      >
        <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
          <polyline points="7 10 12 15 17 10" />
          <line x1="12" x2="12" y1="15" y2="3" />
        </svg>
        {exporting ? 'Rendering…' : 'Export'}
      </button>
    </div>
  )
}

function ExportResult({ exported, tracks }: { exported: ExportState; tracks: Track[] }) {
  const spots = useRef<HTMLDetailsElement>(null)
  // The open list hangs over the player (bug C): a click anywhere else or Escape closes it, so it
  // never swallows a click meant for Target or Preview.
  useEffect(() => {
    const close = (event: Event) => {
      const list = spots.current
      if (!list?.open) return
      if (event instanceof KeyboardEvent ? event.key === 'Escape' : !list.contains(event.target as Node)) {
        list.open = false
      }
    }
    document.addEventListener('pointerdown', close, true)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('pointerdown', close, true)
      document.removeEventListener('keydown', close)
    }
  }, [])

  if (exported.kind === 'none') return null
  if (exported.kind === 'failed') {
    return (
      <span className={styles.failed} role="alert">
        Export failed: {exported.message}
      </span>
    )
  }
  const { result, stale } = exported
  const names = trackNames(tracks)
  return (
    <span className={styles.result}>
      <a
        href={result.url}
        download={result.name}
        aria-label={`Download export (${formatTime(result.duration)})`}
      >
        Download<span className={styles.wide}> export</span> ({formatTime(result.duration)})
      </a>
      {stale && (
        <span className={styles.stale} title="The timeline changed since this export. Export again for the current edit.">
          Out of date
        </span>
      )}
      {result.issues.length > 0 && (
        <details ref={spots}>
          <summary>
            {result.issues.length} {result.issues.length === 1 ? 'spot' : 'spots'} to check
          </summary>
          <ul>
            {result.issues.map((issue) => (
              <li key={issue}>{namedIssue(issue, names)}</li>
            ))}
          </ul>
        </details>
      )}
    </span>
  )
}

