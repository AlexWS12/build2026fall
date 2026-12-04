import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import type { ProjectInfo } from '../api/types'
import styles from './ProjectsSection.module.css'

/** How many cards show before "Show all". */
const FIRST_SHOWN = 6

/** The start screen's project shelf: open, rename or delete what's already on the server. */
export function ProjectsSection({
  projects,
  disabled,
  thumbnailUrl,
  onOpen,
  onRename,
  onDelete,
}: {
  /** Newest first, as the server lists them. */
  projects: ProjectInfo[]
  /** While a project is opening or uploading. */
  disabled: boolean
  /** Where a project's source video plays from, for the card's still. None: a plain tile. */
  thumbnailUrl?: (projectId: string) => string
  onOpen: (projectId: string) => void
  /** Rejects with the reason, shown on the card. */
  onRename: (projectId: string, name: string) => Promise<void>
  onDelete: (projectId: string) => Promise<void>
}) {
  const [showAll, setShowAll] = useState(false)
  const [query, setQuery] = useState('')

  const filtered = query.trim()
    ? projects.filter((p) => p.name.toLowerCase().includes(query.trim().toLowerCase()))
    : projects
  const shown = showAll || query.trim() ? filtered : filtered.slice(0, FIRST_SHOWN)

  return (
    <section id="projects" className={styles.section} aria-labelledby="projects-title">
      <div className={styles.head}>
        <div>
          <h2 id="projects-title">Your projects</h2>
          <p className={styles.count}>
            {projects.length === 1 ? '1 project' : `${projects.length} projects`}, newest first
          </p>
        </div>
        {projects.length > FIRST_SHOWN && (
          <label className={styles.search}>
            <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <input
              type="search"
              placeholder="Find a project"
              aria-label="Find a project"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
        )}
      </div>

      {shown.length === 0 ? (
        <p className={styles.empty}>No project is called anything like "{query.trim()}".</p>
      ) : (
        <ul className={styles.grid}>
          {shown.map((info) => (
            <ProjectCard
              key={info.project_id}
              info={info}
              disabled={disabled}
              thumbnailUrl={thumbnailUrl}
              onOpen={onOpen}
              onRename={onRename}
              onDelete={onDelete}
            />
          ))}
        </ul>
      )}

      {!query.trim() && filtered.length > FIRST_SHOWN && (
        <button type="button" className={styles.more} onClick={() => setShowAll(!showAll)}>
          {showAll ? 'Show fewer' : `Show all ${filtered.length}`}
        </button>
      )}
    </section>
  )
}

type Mode = 'idle' | 'menu' | 'rename' | 'renaming' | 'confirm' | 'deleting'

function ProjectCard({
  info,
  disabled,
  thumbnailUrl,
  onOpen,
  onRename,
  onDelete,
}: {
  info: ProjectInfo
  disabled: boolean
  thumbnailUrl?: (projectId: string) => string
  onOpen: (projectId: string) => void
  onRename: (projectId: string, name: string) => Promise<void>
  onDelete: (projectId: string) => Promise<void>
}) {
  const [mode, setMode] = useState<Mode>('idle')
  const [draft, setDraft] = useState(info.name)
  const [error, setError] = useState<string | null>(null)
  const [stillFailed, setStillFailed] = useState(false)
  const cardRef = useRef<HTMLLIElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  /** Set by Escape, so the blur as the field goes away doesn't save what was typed. */
  const cancelled = useRef(false)
  const menuId = useId()

  // Multi-clip projects (F-62) list their clips; older ones have no `clips` field at all.
  const clips = (info as { clips?: unknown[] }).clips?.length ?? 0
  const busy = disabled || mode === 'renaming' || mode === 'deleting'

  // Close the menu on a click anywhere else.
  useEffect(() => {
    if (mode !== 'menu') return
    const close = (event: PointerEvent) => {
      if (!cardRef.current?.contains(event.target as Node)) setMode('idle')
    }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [mode])

  // Focus the first item when the menu opens.
  useEffect(() => {
    if (mode === 'menu') menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus()
  }, [mode])

  function closeMenu() {
    setMode('idle')
    triggerRef.current?.focus()
  }

  function onMenuKey(event: KeyboardEvent) {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])
    const at = items.indexOf(document.activeElement as HTMLElement)
    if (event.key === 'Escape' || event.key === 'Tab') {
      event.preventDefault()
      closeMenu()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      items[(at + step + items.length) % items.length]?.focus()
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault()
      items[event.key === 'Home' ? 0 : items.length - 1]?.focus()
    }
  }

  async function saveName() {
    const name = draft.trim()
    if (!name || name === info.name) {
      setDraft(info.name)
      setMode('idle')
      return
    }
    setMode('renaming')
    setError(null)
    try {
      await onRename(info.project_id, name)
      setMode('idle')
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't rename the project.")
      setMode('rename')
    }
  }

  async function remove() {
    setMode('deleting')
    setError(null)
    try {
      await onDelete(info.project_id)
      // The card goes away with the list; nothing more to do here.
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't delete the project.")
      setMode('idle')
    }
  }

  return (
    <li ref={cardRef} className={`${styles.card}${mode === 'menu' ? ` ${styles.menuOpen}` : ''}`}>
      <button
        type="button"
        className={styles.open}
        disabled={busy || mode === 'rename' || mode === 'confirm'}
        onClick={() => onOpen(info.project_id)}
        aria-label={`Open ${info.name}`}
      >
        <span className={styles.thumb} data-hue={hue(info.project_id)} aria-hidden="true">
          {thumbnailUrl && !stillFailed ? (
            <video
              src={`${thumbnailUrl(info.project_id)}#t=0.5`}
              preload="metadata"
              muted
              playsInline
              tabIndex={-1}
              onError={() => setStillFailed(true)}
            />
          ) : (
            <span className={styles.initial}>{info.name.slice(0, 1).toUpperCase()}</span>
          )}
          {clips > 0 && <span className={styles.badge}>{clips} clips</span>}
        </span>
      </button>

      <div className={styles.meta}>
        {mode === 'rename' || mode === 'renaming' ? (
          <form
            className={styles.rename}
            onSubmit={(event) => {
              event.preventDefault()
              void saveName()
            }}
          >
            <input
              aria-label="Project name"
              value={draft}
              maxLength={100}
              autoFocus
              disabled={mode === 'renaming'}
              onFocus={(event) => event.target.select()}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  cancelled.current = true
                  setDraft(info.name)
                  setError(null)
                  setMode('idle')
                }
              }}
              onBlur={() => {
                if (!cancelled.current && mode === 'rename') void saveName()
              }}
            />
          </form>
        ) : (
          <span className={styles.name} title={info.name}>
            {info.name}
          </span>
        )}
        <span className={styles.when}>
          <time dateTime={info.created_at} title={new Date(info.created_at).toLocaleString()}>
            {ago(info.created_at)}
          </time>
          {clips === 0 && info.video.ext && <> · {info.video.ext.replace('.', '').toUpperCase()}</>}
        </span>
        {error && (
          <span className={styles.error} role="alert">
            {error}
          </span>
        )}
      </div>

      <button
        ref={triggerRef}
        type="button"
        className={styles.more3}
        aria-label={`Options for ${info.name}`}
        aria-haspopup="menu"
        aria-expanded={mode === 'menu'}
        aria-controls={mode === 'menu' ? menuId : undefined}
        disabled={busy || mode === 'confirm'}
        onClick={() => (mode === 'menu' ? setMode('idle') : setMode('menu'))}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="5" cy="12" r="1.6" />
          <circle cx="12" cy="12" r="1.6" />
          <circle cx="19" cy="12" r="1.6" />
        </svg>
      </button>

      {mode === 'menu' && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={`${info.name} options`}
          className={styles.menu}
          onKeyDown={onMenuKey}
        >
          <button type="button" role="menuitem" tabIndex={-1} onClick={() => onOpen(info.project_id)}>
            <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M14 3h7v7" />
              <path d="M10 14 21 3" />
              <path d="M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5" />
            </svg>
            Open
          </button>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            onClick={() => {
              cancelled.current = false
              setDraft(info.name)
              setError(null)
              setMode('rename')
            }}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 20h9" />
              <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
            </svg>
            Rename
          </button>
          <span className={styles.separator} role="separator" />
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={styles.danger}
            onClick={() => {
              setError(null)
              setMode('confirm')
            }}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M3 6h18" />
              <path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2" />
              <path d="M19 6 18 20a2 2 0 0 1-2 1H8a2 2 0 0 1-2-1L5 6" />
            </svg>
            Delete
          </button>
        </div>
      )}

      {(mode === 'confirm' || mode === 'deleting') && (
        <div
          className={styles.confirm}
          role="alertdialog"
          aria-labelledby={`${menuId}-confirm`}
          onKeyDown={(event) => event.key === 'Escape' && mode === 'confirm' && closeMenu()}
        >
          <p id={`${menuId}-confirm`}>
            Delete <strong>{info.name}</strong>? Its edits, chat and exports go too. This can't be undone.
          </p>
          <div>
            <button type="button" onClick={closeMenu} disabled={mode === 'deleting'} autoFocus>
              Cancel
            </button>
            <button
              type="button"
              className={styles.dangerButton}
              onClick={() => void remove()}
              disabled={mode === 'deleting'}
            >
              {mode === 'deleting' ? 'Deleting…' : 'Delete'}
            </button>
          </div>
        </div>
      )}
    </li>
  )
}

/** "just now", "5 min ago", "3 days ago", or the date. */
function ago(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, (now - new Date(iso).getTime()) / 1000)
  if (seconds < 60) return 'just now'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return hours === 1 ? '1 hour ago' : `${hours} hours ago`
  const days = Math.floor(hours / 24)
  if (days < 7) return days === 1 ? 'yesterday' : `${days} days ago`
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

/** One of four tile tints, steady per project. */
function hue(id: string): number {
  let sum = 0
  for (const ch of id) sum = (sum + ch.charCodeAt(0)) % 4
  return sum
}
