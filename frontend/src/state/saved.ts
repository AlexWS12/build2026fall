import type { ExportReply, TimelineState } from '../api/types'
import type { ChatEntry, OpenProject } from './session'

/**
 * What the server doesn't keep about a session, kept in the browser so a reload brings it back
 * (bug 6 of the demo dry runs): the UI's own chat notes (undo, redo, hand edits, targets), the
 * last export's link, and whether the transcript was shown. The timeline and the chat requests
 * already come back from the server.
 *
 * Per browser only: another browser or a cleared storage opens the project as before, without
 * these. Nothing here is the truth about the edit; it only restores what the screen showed.
 */
export interface SavedProject {
  /** Each note with the number of chat requests before it, so it goes back in the same place. */
  notes: { after: number; text: string }[]
  /** `timeline`: the timeline the file was rendered from, to tell on reopen whether it's stale. */
  export: { result: ExportReply; stale: boolean; timeline: string } | null
  /** The transcript was made in an earlier visit, so the server has it cached. */
  transcribed: boolean
}

const VERSION = 1
const key = (projectId: string) => `vibe:project:${projectId}`

/** How many chat requests come before each entry: one per request id, as the server lists them. */
function requestsBefore(chat: ChatEntry[]): number[] {
  const seen = new Set<string>()
  return chat.map((entry) => {
    const count = seen.size
    if (entry.kind === 'agent') seen.add(entry.requestId)
    return count
  })
}

export function toSaved(project: OpenProject, earlier: SavedProject | null): SavedProject {
  const before = requestsBefore(project.chat)
  const notes = project.chat.flatMap((entry, i) =>
    entry.kind === 'note' ? [{ after: before[i], text: entry.text }] : [],
  )
  const exported = project.export
  let saved: SavedProject['export'] = null
  if (exported.kind === 'ready') {
    // Once stale, the timeline it was rendered from is no longer on screen: keep the one saved.
    const timeline =
      exported.stale && earlier?.export?.result.name === exported.result.name
        ? earlier.export.timeline
        : JSON.stringify(project.timeline)
    saved = { result: exported.result, stale: exported.stale, timeline }
  }
  // Once made, the server keeps it cached: stays true while a reopen is still bringing it back.
  const transcribed = project.transcript !== null || (earlier?.transcribed ?? false)
  return { notes, export: saved, transcribed }
}

/** Puts the saved notes back among the chat requests read from the server. */
export function withNotes(chat: ChatEntry[], notes: SavedProject['notes']): ChatEntry[] {
  if (!notes.length) return chat
  const before = requestsBefore(chat)
  const out: ChatEntry[] = []
  let next = 0
  const placeUpTo = (count: number) => {
    while (next < notes.length && notes[next].after <= count) {
      out.push({ kind: 'note', id: `s${next}`, text: notes[next].text })
      next += 1
    }
  }
  chat.forEach((entry, i) => {
    // A note saved after request n goes before the next request's own entries.
    if (entry.kind === 'user' || entry.kind === 'agent') placeUpTo(before[i])
    out.push(entry)
  })
  placeUpTo(Infinity)
  return out
}

/** The export as the reopened project should show it: stale if the timeline moved since. */
export function restoredExport(
  saved: SavedProject['export'],
  timeline: TimelineState,
): OpenProject['export'] {
  if (!saved) return { kind: 'none' }
  const stale = saved.stale || saved.timeline !== JSON.stringify(timeline)
  return { kind: 'ready', result: saved.result, stale }
}

export function loadSaved(projectId: string): SavedProject | null {
  try {
    const raw = window.localStorage.getItem(key(projectId))
    if (!raw) return null
    const data = JSON.parse(raw) as { v?: unknown } & Partial<SavedProject>
    if (data.v !== VERSION || !Array.isArray(data.notes) || typeof data.transcribed !== 'boolean') {
      return null
    }
    const notes = data.notes.filter(
      (n): n is SavedProject['notes'][number] =>
        typeof n?.after === 'number' && typeof n?.text === 'string',
    )
    const exp = data.export
    const exported =
      exp && typeof exp.result?.url === 'string' && typeof exp.timeline === 'string'
        ? { result: exp.result, stale: exp.stale === true, timeline: exp.timeline }
        : null
    return { notes, export: exported, transcribed: data.transcribed }
  } catch (error) {
    console.warn("couldn't read what this browser saved about the project", error)
    return null
  }
}

export function storeSaved(projectId: string, saved: SavedProject): void {
  try {
    window.localStorage.setItem(key(projectId), JSON.stringify({ v: VERSION, ...saved }))
  } catch (error) {
    // Storage full or switched off: a reload then loses these, as before.
    console.warn("couldn't save the project's notes and export link in this browser", error)
  }
}
