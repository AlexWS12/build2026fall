// Dry run 3: undo notes and history rows say what was done in words, never an op's name
// (bug 10, "Undid: move_clip."), and a trim reads as a trim (old bug 7).
import { expect, test } from 'vitest'
import type { HistoryEntry, HistoryReply, TimelineState } from '../api/types'
import { requestLabel } from '../components/history'
import { initialSession, transition, type Session, type SessionEvent } from './session'

const empty: TimelineState = {
  schema_version: 1,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}

const hand = (kinds: string[], status: 'applied' | 'undone' = 'applied'): HistoryEntry => ({
  request_id: 'r_1',
  source: 'user',
  status,
  kinds,
  text: null,
  reply: null,
})

const historyOf = (entry: HistoryEntry): HistoryReply => ({
  requests: [entry],
  can_undo: entry.status === 'applied',
  can_redo: entry.status === 'undone',
})

function play(events: SessionEvent[], from: Session = initialSession): Session {
  return events.reduce((session, event) => {
    const next = transition(session, event)
    expect(next, `${event.type} was refused`).not.toBe(session)
    return next
  }, from)
}

/** The note an undo of this one hand edit leaves in the chat. */
function undoNote(kinds: string[]): string | undefined {
  const session = play([
    { type: 'open_started', label: 'Opening…' },
    {
      type: 'open_succeeded',
      snapshot: {
        detail: {
          info: {
            storage_version: 1,
            project_id: 'prj_1',
            name: 'beach + 1 more',
            created_at: '2026-12-04T00:00:00Z',
            video: { sha256: 'a'.repeat(64), ext: '.mp4', original_name: 'joined.mp4' },
          },
          video: { duration: 10, width: 640, height: 360, fps: 30, has_audio: true },
          analysed: true,
        },
        videoUrl: '/api/projects/prj_1/video',
        timeline: empty,
        history: historyOf(hand(kinds)),
        tracks: [],
        analysed: true,
        messages: [],
        review: null,
        reviewError: null,
        pending: null,
        pendingError: null,
      },
    },
    { type: 'undo_started' },
    {
      type: 'history_settled',
      sync: {
        timeline: empty,
        history: historyOf(hand(kinds, 'undone')),
        review: null,
        reviewError: null,
        pending: null,
        pendingError: null,
      },
    },
  ])
  if (session.status !== 'open') throw new Error('expected an open session')
  const note = session.project.chat.at(-1)
  return note?.kind === 'note' ? note.text : undefined
}

test('undoing a clip change says what it was in words', () => {
  expect(undoNote(['move_clip'])).toBe('Undid: a clip move.')
  expect(undoNote(['add_clip'])).toBe('Undid: an added clip.')
  expect(undoNote(['remove_clip'])).toBe('Undid: a clip removal.')
})

test('a kind the UI does not know yet still reads without underscores', () => {
  expect(undoNote(['split_clip'])).toBe('Undid: split clip.')
})

test('a trim reads as a trim in the undo note and the history', () => {
  // The trim handles cut both ends: two cuts as the user.
  expect(undoNote(['cut', 'cut'])).toBe('Undid: a trim.')
  expect(requestLabel(hand(['cut', 'cut']))).toBe('Hand edit: trim')
  // One cut can't be told from the review queue's Cut, so it stays a cut.
  expect(undoNote(['cut'])).toBe('Undid: a cut.')
  expect(requestLabel(hand(['cut']))).toBe('Hand edit: cut')
  // The agent's two cuts are not a trim by hand.
  expect(requestLabel({ ...hand(['cut', 'cut']), source: 'agent' })).toBe('Edit: cut')
})
