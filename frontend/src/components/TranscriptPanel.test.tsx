import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Diarization, Transcript } from '../api/types'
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
