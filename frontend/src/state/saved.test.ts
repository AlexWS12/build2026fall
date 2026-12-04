import { afterEach, describe, expect, test } from 'vitest'
import type { ChatRecord, ExportReply, HistoryReply, TimelineState } from '../api/types'
import { loadSaved, storeSaved, toSaved, withNotes, type SavedProject } from './saved'
import {
  initialSession,
  transition,
  type ChatEntry,
  type OpenProject,
  type Session,
  type SessionEvent,
  type Snapshot,
} from './session'

const emptyTimeline: TimelineState = {
  schema_version: 1,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}
const cutTimeline: TimelineState = {
  ...emptyTimeline,
  cuts: [{ start: 2, end: 4 }],
}

const noHistory: HistoryReply = { requests: [], can_undo: false, can_redo: false }
const nothing = { review: null, reviewError: null, pending: null, pendingError: null }

const record = (id: string, text: string): ChatRecord => ({
  request_id: id,
  text,
  status: 'applied',
  reply: `Done: ${text}.`,
  steps: [],
  at: '2026-11-30T00:00:00Z',
})

const snapshot = (overrides: Partial<Snapshot> = {}): Snapshot => ({
  detail: {
    info: {
      storage_version: 1,
      project_id: 'prj_1',
      name: 'street',
      created_at: '2026-11-14T00:00:00Z',
      video: { sha256: 'a'.repeat(64), ext: '.mp4', original_name: 'street.mp4' },
    },
    video: { duration: 20, width: 640, height: 360, fps: 24, has_audio: true },
    analysed: true,
  },
  videoUrl: '/api/projects/prj_1/video',
  timeline: emptyTimeline,
  history: noHistory,
  tracks: [],
  analysed: true,
  messages: [],
  ...nothing,
  ...overrides,
})

const exported: ExportReply = {
  name: 'export_1.mp4',
  url: '/api/projects/prj_1/exports/export_1.mp4',
  duration: 18,
  issues: [],
}

function play(events: SessionEvent[], from: Session = initialSession): Session {
  return events.reduce((session, event) => {
    const next = transition(session, event)
    expect(next, `${event.type} was refused`).not.toBe(session)
    return next
  }, from)
}

const project = (session: Session): OpenProject => {
  if (session.status !== 'open') throw new Error(`expected an open session, got ${session.status}`)
  return session.project
}

const reopen = (overrides: Partial<Snapshot>) =>
  project(
    play([
      { type: 'open_started', label: 'Opening the project…' },
      { type: 'open_succeeded', snapshot: snapshot(overrides) },
    ]),
  )

const texts = (chat: ChatEntry[]) =>
  chat.map((e) => (e.kind === 'user' ? `> ${e.text}` : e.kind === 'note' ? `note: ${e.text}` : e.kind))

afterEach(() => window.localStorage.clear())

describe('a reload brings back what the server does not keep (bug 6)', () => {
  test('notes go back between the same chat requests', () => {
    const chat: ChatEntry[] = [
      { kind: 'note', id: 'e0', text: 'Analysed the video: 3 targets found.' },
      { kind: 'user', id: 'e1', text: 'blur all faces' },
      { kind: 'agent', id: 'e2', requestId: 'r_1', status: 'applied', text: 'x', steps: [] },
      { kind: 'note', id: 'e3', text: 'Removed the blur on person 2. Undo brings it back.' },
      { kind: 'note', id: 'e4', text: 'Undid: a mask removal.' },
      { kind: 'user', id: 'e5', text: 'mute 0:08 to 0:10' },
      { kind: 'agent', id: 'e6', requestId: 'r_2', status: 'applied', text: 'x', steps: [] },
      { kind: 'note', id: 'e7', text: 'Trimmed to 0:01.8–0:19.' },
    ]
    const before = { ...reopen({}), chat }
    const saved = toSaved(before, null)
    expect(saved.notes.map((n) => n.after)).toEqual([0, 1, 1, 2])

    const after = reopen({
      messages: [record('r_1', 'blur all faces'), record('r_2', 'mute 0:08 to 0:10')],
      saved,
    })
    expect(texts(after.chat)).toEqual(texts(chat))
  })

  test('the export link comes back, fresh while the timeline is the one rendered', () => {
    const shown = { ...reopen({}), export: { kind: 'ready' as const, result: exported, stale: false } }
    const saved = toSaved(shown, null)
    expect(reopen({ saved }).export).toEqual({ kind: 'ready', result: exported, stale: false })
  })

  test('the export is stale on reopen if the timeline moved after it', () => {
    const shown = { ...reopen({}), export: { kind: 'ready' as const, result: exported, stale: false } }
    const saved = toSaved(shown, null)
    expect(reopen({ saved, timeline: cutTimeline }).export).toMatchObject({ stale: true })
  })

  test('a stale export keeps the timeline it was rendered from, so undoing back stays stale-safe', () => {
    const fresh = toSaved(
      { ...reopen({}), export: { kind: 'ready', result: exported, stale: false } },
      null,
    )
    const stale = toSaved(
      {
        ...reopen({ timeline: cutTimeline }),
        export: { kind: 'ready', result: exported, stale: true },
      },
      fresh,
    )
    expect(stale.export?.timeline).toBe(fresh.export?.timeline)
    expect(stale.export?.stale).toBe(true)
  })

  test('the transcript stays marked as made while a reopen brings it back', () => {
    const earlier: SavedProject = { notes: [], export: null, transcribed: true }
    expect(toSaved(reopen({}), earlier).transcribed).toBe(true)
    expect(toSaved(reopen({}), null).transcribed).toBe(false)
  })

  test('bringing the transcript back can fail quietly: no chat line, Transcribe still offered', () => {
    const session = play(
      [
        { type: 'open_started', label: 'Opening the project…' },
        { type: 'open_succeeded', snapshot: snapshot() },
        { type: 'transcript_started' },
        { type: 'activity_failed', message: 'transcription isn’t available', quiet: true },
      ],
    )
    expect(project(session).chat).toEqual([])
    expect(project(session).activity.kind).toBe('idle')
    expect(project(session).transcript).toBeNull()
  })

  test('saved data round-trips through the browser storage, per project', () => {
    const saved: SavedProject = {
      notes: [{ after: 1, text: 'Undid: a cut.' }],
      export: { result: exported, stale: false, timeline: '{}' },
      transcribed: true,
    }
    storeSaved('prj_1', saved)
    expect(loadSaved('prj_1')).toEqual(saved)
    expect(loadSaved('prj_2')).toBeNull()
  })

  test('unreadable or old saved data is ignored, not trusted', () => {
    window.localStorage.setItem('vibe:project:prj_1', '{not json')
    expect(loadSaved('prj_1')).toBeNull()
    window.localStorage.setItem('vibe:project:prj_1', JSON.stringify({ v: 0, notes: [] }))
    expect(loadSaved('prj_1')).toBeNull()
  })

  test('with nothing saved a reopen is as before', () => {
    const after = reopen({ messages: [record('r_1', 'blur all faces')], saved: null })
    expect(texts(after.chat)).toEqual(['> blur all faces', 'agent'])
    expect(after.export).toEqual({ kind: 'none' })
    expect(withNotes(after.chat, [])).toBe(after.chat)
  })
})
