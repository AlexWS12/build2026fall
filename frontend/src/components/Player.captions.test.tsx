import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test } from 'vitest'
import type { TimelineState, Track } from '../api/types'
import { Player } from './Player'

// Dry run 3, bug 2: the browser drew CC inside the <video>, under the masks, so a blur over the
// bottom of the frame blurred the caption too. The player now draws the active cue itself,
// above the masks, and keeps the track 'hidden' so the browser never draws it.

/** jsdom has no text tracks: a stand-in with the parts the player uses. */
class FakeTrack extends EventTarget {
  mode: TextTrackMode = 'disabled'
  activeCues: { text: string }[] = []
  say(...texts: string[]) {
    this.activeCues = texts.map((text) => ({ text }))
    act(() => {
      this.dispatchEvent(new Event('cuechange'))
    })
  }
}

let current: FakeTrack
beforeEach(() => {
  current = new FakeTrack()
  Object.defineProperty(HTMLMediaElement.prototype, 'textTracks', {
    configurable: true,
    get: () => [current],
  })
})
afterEach(() => {
  delete (HTMLMediaElement.prototype as { textTracks?: unknown }).textTracks
})

// A blurred person standing over the bottom-middle of the frame, where captions go.
const person: Track = {
  track_id: 'trk_person',
  label: 'person',
  source: 'detector',
  keyframes: [{ t: 0, box: [0.3, 0.2, 0.7, 1], conf: 0.9, state: 'detected' }],
}
const state: TimelineState = {
  schema_version: 1,
  masks: {
    trk_person: [
      {
        start: 0,
        end: null,
        op_id: 'op_1',
        request_id: 'r_1',
        effect: { type: 'blur', padding: 0, strength: null },
      },
    ],
  },
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}

function player(captionsSrc = '/c.vtt') {
  return (
    <Player
      src="blob:video"
      state={state}
      tracks={[person]}
      analysed
      captionsSrc={captionsSrc}
      onDuration={() => {}}
    />
  )
}

test('CC draws the active cue above the masks, and the browser never draws the track', () => {
  const { container } = render(player())
  expect(current.mode).toBe('hidden')
  fireEvent.click(screen.getByRole('button', { name: 'CC' }))
  current.say('<v Speaker 1>to the demo.</v>')

  const caption = screen.getByTestId('captions')
  expect(caption).toHaveTextContent(/^to the demo\.$/)
  // The mask still covers what it covered; the caption comes after it, so it's drawn above it.
  const mask = container.querySelector('[class*="mask"]')!
  expect(mask).toBeInTheDocument()
  expect(mask.compareDocumentPosition(caption) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(current.mode).toBe('hidden')
})

test('the caption follows the cues, and CC off hides it', () => {
  render(player())
  fireEvent.click(screen.getByRole('button', { name: 'CC' }))
  current.say('first line', 'second &amp; last')
  expect(screen.getByTestId('captions').textContent).toBe('first line\nsecond & last')
  current.say()
  expect(screen.queryByTestId('captions')).toBeNull()

  current.say('hello')
  fireEvent.click(screen.getByRole('button', { name: 'CC' }))
  expect(screen.queryByTestId('captions')).toBeNull()
  expect(current.mode).toBe('hidden')
})

test('after an edit the new subtitle file is followed, not the old one', () => {
  const { rerender } = render(player('/c.vtt?v=1'))
  fireEvent.click(screen.getByRole('button', { name: 'CC' }))
  current.say('the old words')
  const old = current

  current = new FakeTrack()
  rerender(player('/c.vtt?v=2'))
  expect(document.querySelector('track')).toHaveAttribute('src', '/c.vtt?v=2')
  expect(current.mode).toBe('hidden')
  expect(screen.queryByTestId('captions')).toBeNull()

  current.say('the new words')
  expect(screen.getByTestId('captions')).toHaveTextContent('the new words')
  // The old track's cues don't come back.
  old.say('stale')
  expect(screen.getByTestId('captions')).toHaveTextContent('the new words')
})
