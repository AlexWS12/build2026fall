import { expect, test } from 'vitest'
import type { Box, Rule, TimelineState, Track } from '../api/types'
import { boxAt, cutAt, HOLD_SECONDS, masksAt, mutedAt, outputDuration } from './preview'

const empty: TimelineState = {
  schema_version: 1,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}

const face: Track = {
  track_id: 'trk_1',
  label: 'face',
  source: 'detector',
  keyframes: [
    { t: 1, box: [0.1, 0.1, 0.2, 0.2], conf: 0.9, state: 'detected' },
    { t: 2, box: [0.3, 0.1, 0.4, 0.2], conf: 0.9, state: 'detected' },
    { t: 6, box: [0.7, 0.5, 0.8, 0.6], conf: 0.9, state: 'detected' },
  ],
}

const close = (actual: number[], expected: number[]) =>
  actual.forEach((value, i) => expect(value).toBeCloseTo(expected[i]))

test('a box moves in a straight line between nearby keyframes', () => {
  close(boxAt(face, 1.5), [0.2, 0.1, 0.3, 0.2])
})

test('past either end of a track, the nearest box is held', () => {
  expect(boxAt(face, 0)).toEqual([0.1, 0.1, 0.2, 0.2])
  expect(boxAt(face, 60)).toEqual([0.7, 0.5, 0.8, 0.6])
})

test('across a long gap the box covers both keyframes and the space between', () => {
  expect(boxAt(face, 4)).toEqual([0.3, 0.1, 0.8, 0.6])
})

const blurred: TimelineState = {
  ...empty,
  masks: {
    trk_1: [
      {
        start: 0,
        end: 3,
        op_id: 'op_1',
        request_id: 'r_1',
        effect: { type: 'blur', padding: 0.5, strength: null },
      },
    ],
    trk_gone: [
      {
        start: 0,
        end: null,
        op_id: 'op_2',
        request_id: 'r_2',
        effect: { type: 'box', padding: 0, strength: null },
      },
    ],
  },
}

test('masks in effect are padded, and end when their span ends', () => {
  const [mask] = masksAt(blurred, [face], 1, true)
  expect(mask.trackId).toBe('trk_1')
  close(mask.box!, [0.05, 0.05, 0.25, 0.25])
  expect(masksAt(blurred, [face], 3, true).map((m) => m.trackId)).toEqual(['trk_gone'])
})

test('a masked track with no geometry covers the whole frame', () => {
  const masks = masksAt(blurred, [face], 1, true)
  expect(masks.find((m) => m.trackId === 'trk_gone')?.box).toBeNull()
})

const cutAndMuted: TimelineState = {
  ...empty,
  cuts: [
    { start: 0, end: 5 },
    { start: 50, end: null },
  ],
  mutes: [
    { start: 10, end: 20, op_id: 'op_3', request_id: 'r_3', speaker: null },
    { start: 30, end: 40, op_id: 'op_4', request_id: 'r_4', speaker: 'spk_1' },
  ],
}

test('finds the cut a time falls in; ranges exclude their end', () => {
  expect(cutAt(cutAndMuted, 2)).toEqual({ start: 0, end: 5 })
  expect(cutAt(cutAndMuted, 5)).toBeNull()
  expect(cutAt(cutAndMuted, 55)).toEqual({ start: 50, end: null })
})

test('only an all-audio mute silences the preview', () => {
  expect(mutedAt(cutAndMuted, 15)).toBe(true)
  expect(mutedAt(cutAndMuted, 35)).toBe(false)
  expect(mutedAt(cutAndMuted, 25)).toBe(false)
})

test('the output is the source without its cuts', () => {
  expect(outputDuration(cutAndMuted, 60)).toBe(45)
  expect(outputDuration(empty, 60)).toBe(60)
})

// --- Standing rules (F-51): the same matching, window and order as render/frame.py ---------

const person = (trackId: string, box: Box, extra: Partial<Track> = {}): Track => ({
  track_id: trackId,
  label: 'person',
  source: 'detector',
  keyframes: [2, 3, 4].map((t) => ({ t, box, conf: 0.9, state: 'detected' as const })),
  ...extra,
})

const LEFT: Box = [0, 0, 0.25, 0.25]
const RIGHT: Box = [0.5, 0.5, 1, 1]
const BOXED = { type: 'box' as const, padding: 0, strength: null }

const ruled = (rule: Partial<Rule> = {}, state: TimelineState = empty): TimelineState => ({
  ...state,
  rules: [
    ...state.rules,
    {
      rule_id: 'rule_1',
      category: 'person',
      except_identities: [],
      effect: BOXED,
      time_range: null,
      ...rule,
    },
  ],
})

test('a rule masks every track with its label, and nothing else', () => {
  const tracks = [person('trk_1', LEFT), person('trk_2', RIGHT, { label: 'face' })]
  const masks = masksAt(ruled(), tracks, 3, true)
  expect(masks.map((m) => [m.trackId, m.ruleId])).toEqual([['trk_1', 'rule_1']])
  expect(masks[0].box).toEqual(LEFT)
})

test('an excepted identity stays visible, and an unknown or missing one is masked', () => {
  const tracks = [
    person('trk_me', LEFT, { identity: 'id_me' }),
    person('trk_null', RIGHT, { identity: null }),
    person('trk_none', RIGHT),
  ]
  const state = ruled({ except_identities: ['id_me'] })
  const ids = masksAt(state, tracks, 3, true).map((m) => m.trackId)
  expect(ids).toEqual(['trk_none', 'trk_null'])
})

test('a rule follows its time range', () => {
  const state = ruled({ time_range: { start: 2.5, end: 3.5 } })
  const tracks = [person('trk_1', LEFT)]
  expect(masksAt(state, tracks, 2.4, true)).toEqual([])
  expect(masksAt(state, tracks, 2.5, true)).toHaveLength(1)
  expect(masksAt(state, tracks, 3.5, true)).toEqual([])
})

test('a track counts from a hold before its first keyframe to a hold after its last', () => {
  const tracks = [person('trk_1', LEFT)] // keyframes 2..4
  expect(masksAt(ruled(), tracks, 2 - HOLD_SECONDS, true)).toHaveLength(1)
  expect(masksAt(ruled(), tracks, 4 + HOLD_SECONDS, true)).toHaveLength(1)
  expect(masksAt(ruled(), tracks, 2 - HOLD_SECONDS - 0.001, true)).toEqual([])
  expect(masksAt(ruled(), tracks, 4 + HOLD_SECONDS + 0.001, true)).toEqual([])
})

test('explicit masks come first, then rules by rule id', () => {
  const explicit: TimelineState = {
    ...empty,
    masks: { trk_1: [{ start: 0, end: null, op_id: 'op_1', request_id: 'r_1', effect: BOXED }] },
  }
  const state = ruled({ rule_id: 'rule_a' }, ruled({ rule_id: 'rule_b' }, explicit))
  const order = masksAt(state, [person('trk_1', LEFT)], 3, true).map((m) => m.ruleId ?? 'mask')
  expect(order).toEqual(['mask', 'rule_a', 'rule_b'])
})

test('a rule on a video that was never analysed covers the whole frame', () => {
  const [mask] = masksAt(ruled(), [], 3, false)
  expect(mask).toMatchObject({ trackId: 'rule_1', ruleId: 'rule_1', box: null })
  expect(masksAt(ruled({ time_range: { start: 5, end: 6 } }), [], 3, false)).toEqual([])
})

test('a rule whose label no detector found covers the whole frame', () => {
  const drawn = person('usr_1', LEFT, { source: 'user' })
  const [mask] = masksAt(ruled(), [drawn], 3, true)
  expect(mask).toMatchObject({ trackId: 'rule_1', ruleId: 'rule_1', box: null })
})
