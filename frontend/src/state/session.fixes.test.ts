// F-42 hand fixes: the session's `restyling` (a selected mask's effect) and `correcting` (its box
// moved on one frame) activities.
import { expect, test } from 'vitest'
import type { CorrectBoxReply, HistoryReply, TimelineState, Track } from '../api/types'
import {
  busyLabel,
  canEditByHand,
  canSend,
  initialSession,
  transition,
  type Session,
  type SessionEvent,
  type Sync,
} from './session'

const empty: TimelineState = {
  schema_version: 1,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}

const span = (type: 'blur' | 'box') => ({
  start: 0,
  end: null,
  op_id: 'op_1',
  request_id: 'r_1',
  effect: { type, padding: 0.15, strength: null },
})

const boxed: TimelineState = { ...empty, masks: { trk_1: [span('box')] } }
const moved: TimelineState = { ...empty, masks: { 'trk_1.fix_a': [span('blur')] } }

const history: HistoryReply = {
  requests: [
    {
      request_id: 'r_2',
      source: 'user',
      status: 'applied',
      kinds: ['set_effect'],
      text: null,
      reply: null,
    },
  ],
  can_undo: true,
  can_redo: false,
}

const nothingWaiting = { pending: null, pendingError: null }
const sync = (timeline: TimelineState): Sync => ({
  timeline,
  history,
  review: null,
  reviewError: null,
  ...nothingWaiting,
})

const corrected: Track = {
  track_id: 'trk_1.fix_a',
  label: 'face',
  source: 'user',
  keyframes: [{ t: 1.5, box: [0.2, 0.2, 0.4, 0.4], conf: 1, state: 'user' }],
}

const reply: CorrectBoxReply = {
  request_id: 'r_3',
  track_id: 'trk_1.fix_a',
  replaces: 'trk_1',
  t: 1.5,
  reply: 'Moved the box on the face at 0:01.5. Undo puts it back.',
}

function play(events: SessionEvent[], from: Session): Session {
  return events.reduce((session, event) => {
    const next = transition(session, event)
    expect(next, `${event.type} was refused`).not.toBe(session)
    return next
  }, from)
}

function opened(waiting: Pick<Sync, 'pending' | 'pendingError'> = nothingWaiting): Session {
  return play(
    [
      { type: 'open_started', label: 'Opening…' },
      {
        type: 'open_succeeded',
        snapshot: {
          detail: {
            info: {
              storage_version: 1,
              project_id: 'prj_1',
              name: 'street',
              created_at: '2026-12-04T00:00:00Z',
              video: { sha256: 'a'.repeat(64), ext: '.mp4', original_name: 'street.mp4' },
            },
            video: { duration: 3, width: 640, height: 360, fps: 20, has_audio: false },
            analysed: true,
          },
          videoUrl: 'blob:street',
          timeline: empty,
          history: { requests: [], can_undo: false, can_redo: false },
          tracks: [],
          analysed: true,
          messages: [],
          review: null,
          reviewError: null,
          ...waiting,
        },
      },
    ],
    initialSession,
  )
}

const project = (session: Session) => {
  if (session.status !== 'open') throw new Error(`expected an open session, got ${session.status}`)
  return session.project
}

test('a new effect takes the server timeline and says what changed', () => {
  const started = play([{ type: 'restyle_started', label: 'face 1', effect: 'box' }], opened())
  expect(busyLabel(started)).toBe('Changing the effect…')
  expect(canEditByHand(started)).toBe(false)

  const done = play([{ type: 'restyle_settled', sync: sync(boxed) }], started)

  expect(project(done)).toMatchObject({ activity: { kind: 'idle' }, timeline: boxed, history })
  expect(project(done).chat).toEqual([
    {
      kind: 'note',
      id: 'e0',
      text: 'Changed the mask on face 1 to a black box. Undo brings the old effect back.',
    },
  ])
  expect(canSend(done)).toBe(true)
})

test('a moved box takes the timeline and the corrected track, and says where', () => {
  const started = play([{ type: 'correct_started', label: 'face 1' }], opened())
  expect(busyLabel(started)).toBe('Moving the box…')

  const done = play(
    [
      {
        type: 'correct_settled',
        reply,
        sync: sync(moved),
        tracks: [corrected],
        refreshError: null,
      },
    ],
    started,
  )

  expect(project(done)).toMatchObject({
    activity: { kind: 'idle' },
    timeline: moved,
    tracks: [corrected],
  })
  expect(project(done).chat).toEqual([
    { kind: 'note', id: 'e0', text: 'Moved the box on face 1 at 0:01.5. Undo puts it back.' },
  ])
})

test('a box moved but not read back is not a failure: the chat says to reopen', () => {
  const done = play(
    [
      { type: 'correct_started', label: 'face 1' },
      { type: 'correct_settled', reply, sync: null, tracks: null, refreshError: 'offline' },
    ],
    opened(),
  )
  expect(project(done)).toMatchObject({ activity: { kind: 'idle' }, timeline: empty, tracks: [] })
  expect(project(done).chat[1]).toMatchObject({
    kind: 'error',
    text: "The box is moved, but the player couldn't be refreshed: offline. Reopen the project to see it.",
  })
})

test('refusals are said in the chat and free the project', () => {
  const restyle = play(
    [
      { type: 'restyle_started', label: 'face 1', effect: 'blur' },
      { type: 'activity_failed', message: 'already blur; nothing to change' },
    ],
    opened(),
  )
  expect(project(restyle).chat.at(-1)).toMatchObject({
    kind: 'error',
    text: "Couldn't change the effect: already blur; nothing to change",
  })
  const correct = play(
    [
      { type: 'correct_started', label: 'face 1' },
      { type: 'activity_failed', message: "that target isn't masked at 0:09.5" },
    ],
    opened(),
  )
  expect(project(correct).chat.at(-1)).toMatchObject({
    kind: 'error',
    text: "Couldn't move the box: that target isn't masked at 0:09.5",
  })
  expect(canSend(correct)).toBe(true)
})

test('hand fixes wait while a cut or keep waits (F-44) or something else is in flight', () => {
  const waiting = opened({ pending: null, pendingError: 'couldn’t read the preview' })
  expect(transition(waiting, { type: 'restyle_started', label: 'x', effect: 'box' })).toBe(waiting)
  expect(transition(waiting, { type: 'correct_started', label: 'x' })).toBe(waiting)

  const busy = play([{ type: 'request_started', text: 'blur faces' }], opened())
  expect(transition(busy, { type: 'correct_started', label: 'x' })).toBe(busy)

  // Stray replies are ignored.
  const idle = opened()
  expect(transition(idle, { type: 'restyle_settled', sync: sync(boxed) })).toBe(idle)
  expect(
    transition(idle, {
      type: 'correct_settled',
      reply,
      sync: sync(moved),
      tracks: [corrected],
      refreshError: null,
    }),
  ).toBe(idle)
})
