import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { BackgroundSpan, TimelineState, Track } from '../api/types'
import { Player } from './Player'
import { backgroundAt, HOLD_SECONDS, KEEP_PADDING } from './preview'
import { lanesOf } from './timeline'
import { TimelineView } from './TimelineView'

// F-63: a background edit changes everything but the people. The player previews it with a hole
// per kept person's padded box (the export keeps their shape when a segmenter is set).

const person = (id: string, label = 'person', source: Track['source'] = 'detector'): Track => ({
  track_id: id,
  label,
  source,
  keyframes: [
    { t: 1, box: [0.4, 0.2, 0.6, 0.8], conf: 0.9, state: 'detected' },
    { t: 2, box: [0.4, 0.2, 0.6, 0.8], conf: 0.9, state: 'detected' },
  ],
})

const span = (over: Partial<BackgroundSpan> = {}): BackgroundSpan => ({
  start: 0,
  end: 5,
  op_id: 'op_1',
  request_id: 'r_1',
  keep: 'person',
  effect: { type: 'color', strength: null, color: '#00b140' },
  ...over,
})

const state = (...background: BackgroundSpan[]): TimelineState => ({
  schema_version: 3,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
  background,
})

test('backgroundAt keeps each person by their padded box, in a rule-like window', () => {
  const s = state(span())
  const at = backgroundAt(s, [person('p1'), person('d1', 'dog')], 1.5, true)
  expect(at?.effect.color).toBe('#00b140')
  expect(at?.keep).toHaveLength(1) // the dog is background
  const [x1, y1, x2, y2] = at!.keep[0]
  expect(x1).toBeCloseTo(0.4 - 0.2 * KEEP_PADDING)
  expect(y1).toBeCloseTo(0.2 - 0.6 * KEEP_PADDING)
  expect(x2).toBeCloseTo(0.6 + 0.2 * KEEP_PADDING)
  expect(y2).toBeCloseTo(0.8 + 0.6 * KEEP_PADDING)
  // Held HOLD_SECONDS either side of the track, then gone: all background.
  expect(backgroundAt(s, [person('p1')], 1 - HOLD_SECONDS / 2, true)?.keep).toHaveLength(1)
  expect(backgroundAt(s, [person('p1')], 0.2, true)?.keep).toEqual([])
  expect(backgroundAt(s, [person('p1')], 3, true)?.keep).toEqual([])
})

test('backgroundAt is null outside its range and for a state from before background edits', () => {
  expect(backgroundAt(state(span()), [person('p1')], 6, true)).toBeNull()
  const { background: _, ...old } = state(span())
  expect(backgroundAt({ ...old, schema_version: 2 }, [person('p1')], 1, true)).toBeNull()
})

test('without an analysis, or no person detected, nobody is kept (the export refuses those)', () => {
  const s = state(span())
  expect(backgroundAt(s, [person('p1')], 1.5, false)?.keep).toEqual([])
  expect(backgroundAt(s, [person('u1', 'person', 'user')], 1.5, true)?.keep).toEqual([])
})

/** On screen from the start: the player begins at 0 s. */
const onScreen = (id: string): Track => ({
  ...person(id),
  keyframes: [{ t: 0, box: [0.4, 0.2, 0.6, 0.8], conf: 0.9, state: 'detected' }],
})

function player(s: TimelineState, tracks: Track[]) {
  render(<Player src="blob:video" state={s} tracks={tracks} analysed onDuration={() => {}} />)
}

test('the player draws a colour background with a hole where the person is', () => {
  player(state(span()), [onScreen('p1')])
  const layer = screen.getByTestId('background')
  expect(layer).toHaveStyle({ background: '#00b140' })
  const url = (layer.getAttribute('style') ?? '').match(/url\("data:image\/svg\+xml,([^"]+)"\)/)
  const image = decodeURIComponent(url?.[1] ?? '')
  expect(image).toContain('<mask id="keep">')
  expect(image.match(/fill="black"/g)).toHaveLength(1) // one hole, the person
})

test('a blurred background is a backdrop blur, under the masks', () => {
  const blur = span({ effect: { type: 'blur', strength: null, color: null } })
  const s: TimelineState = {
    ...state(blur),
    masks: {
      p1: [
        {
          start: 0,
          end: null,
          op_id: 'op_m',
          request_id: 'r_m',
          effect: { type: 'box', padding: 0, strength: null },
        },
      ],
    },
  }
  player(s, [onScreen('p1')])
  const layer = screen.getByTestId('background')
  expect(layer.style.backdropFilter).toMatch(/^blur\(\d+px\)$/)
  // Drawn first, so the masks paint over it.
  expect(layer.parentElement?.firstElementChild).toBe(layer)
})

test('no layer when nothing changes the background, or in Original mode', () => {
  player(state(), [onScreen('p1')])
  expect(screen.queryByTestId('background')).toBeNull()
  cleanup()
  player(state(span()), [onScreen('p1')])
  expect(screen.getByTestId('background')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Original' }))
  expect(screen.queryByTestId('background')).toBeNull()
})

test('the timeline shows background edits in their own lane', () => {
  const s = state(span(), span({ start: 5, end: null, op_id: 'op_2', request_id: 'r_2' }))
  const lane = lanesOf(s).find((l) => l.kind === 'background')
  expect(lane?.spans.map((x) => [x.start, x.end, x.requestId])).toEqual([
    [0, 5, 'r_1'],
    [5, null, 'r_2'],
  ])
  render(<TimelineView state={s} duration={10} />)
  expect(screen.getByText('Background')).toBeInTheDocument()
  expect(
    screen.getByTitle('background #00b140, the people kept (op_1, r_1): 0:00–0:05'),
  ).toBeInTheDocument()
})

test('a state without background edits has no Background lane', () => {
  expect(lanesOf(state()).some((l) => l.kind === 'background')).toBe(false)
})
