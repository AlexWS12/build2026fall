import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Diarization, TimelineState, Transcript } from '../api/types'
import { TranscriptPanel } from './TranscriptPanel'

const transcript: Transcript = {
  model: 'mock',
  language: 'en',
  segments: [
    { start: 1, end: 3, text: 'Hi, thanks for coming.', words: [] },
    { start: 4, end: 6, text: 'Glad to be here.', words: [] },
  ],
}

const speakers: Diarization = {
  model: 'fixture',
  speakers: ['S1', 'S2'],
  turns: [
    { start: 0.5, end: 3.5, speaker: 'S1' },
    { start: 3.8, end: 6.2, speaker: 'S2' },
  ],
}

const panel = (s: Diarization | null) =>
  render(
    <TranscriptPanel
      transcript={transcript}
      speakers={s}
      disabled={false}
      busy={false}
      error={null}
      onTranscribe={() => {}}
    />,
  )

test('each line is named by its speaker, the number "mute speaker 2" takes (F-32)', () => {
  panel(speakers)
  const lines = screen.getAllByRole('listitem').map((li) => li.textContent)
  expect(lines).toEqual(['0:01.00 Speaker 1: Hi, thanks for coming.', '0:04.00 Speaker 2: Glad to be here.'])
})

test('without speaker turns the lines are as before', () => {
  panel(null)
  const lines = screen.getAllByRole('listitem').map((li) => li.textContent)
  expect(lines).toEqual(['0:01.00 Hi, thanks for coming.', '0:04.00 Glad to be here.'])
})

test('after cuts the times read on screen and a line cut out is struck through (dry run 3)', () => {
  // 0:00-0:03 cut in two pieces: all of the first line, and the second starts at 0:01 on screen.
  const state: TimelineState = {
    schema_version: 1,
    masks: {},
    reviewed: {},
    cuts: [
      { start: 0, end: 0.5 },
      { start: 0.5, end: 3 },
    ],
    mutes: [],
    audio_filters: [],
    rules: [],
  }
  render(
    <TranscriptPanel
      transcript={transcript}
      state={state}
      disabled={false}
      busy={false}
      error={null}
      onTranscribe={() => {}}
    />,
  )
  const [first, second] = screen.getAllByRole('listitem')
  expect(first.textContent).toBe('0:00.00 (cut) Hi, thanks for coming.')
  expect(first).toHaveAttribute('title', 'Cut: not in the edited video')
  expect(second.textContent).toBe('0:01.00 Glad to be here.')
  expect(second).not.toHaveAttribute('title')
})
