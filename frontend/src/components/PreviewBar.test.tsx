// F-65 phase 3: a generated look waits for a go-ahead like a cut, with its rendered preview.
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import type { PreviewReply, TimelineState } from '../api/types'
import { PreviewBar } from './PreviewBar'
import { TimelineView } from './TimelineView'

const state: TimelineState = {
  schema_version: 2,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
  looks: [],
}

const sha = '0d3c6a7ad11934c65f10e5e6624fa79d7dc32537928c31cc3811b43ee6f2faaf'
const url = '/api/projects/prj_1/exports/export_0123456789ab.mp4'

function pending(extra: Partial<PreviewReply> = {}): PreviewReply {
  return {
    request_id: 'r_1',
    text: 'make it look like old film',
    reply: "Applied the generated look 'make it look like old film' (the whole video).",
    steps: [],
    state: {
      ...state,
      looks: [
        {
          start: 0,
          end: null,
          op_id: 'op_1',
          request_id: 'r_1',
          code_sha256: sha,
          description: 'make it look like old film',
        },
      ],
    },
    preview: { duration_before: 10, duration_after: 10, removed: [] },
    problem: null,
    look: { url, description: 'make it look like old film', code_sha256: sha },
    ...extra,
  }
}

function bar(reply: PreviewReply | null) {
  const onAccept = vi.fn()
  const onReject = vi.fn()
  render(<PreviewBar pending={reply} busy={false} onAccept={onAccept} onReject={onReject} />)
  return { onAccept, onReject }
}

test("a look's preview plays the server's render, and Apply applies it", () => {
  const { onAccept, onReject } = bar(pending())
  const video = screen.getByLabelText('Preview of the look: make it look like old film')
  expect(video.tagName).toBe('VIDEO')
  expect(video).toHaveAttribute('src', url)
  expect(screen.getByRole('group')).toHaveTextContent('Previewing a generated look')
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
  expect(onAccept).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
  expect(onReject).toHaveBeenCalledOnce()
})

test('a cut has no look preview: the player already shows it', () => {
  bar(pending({ look: null }))
  expect(screen.queryByLabelText(/Preview of the look/)).toBeNull()
  expect(screen.getByRole('group')).toHaveTextContent('Previewing: nothing is applied yet.')
})

test('a look that no longer applies can only be discarded, and its preview is not shown', () => {
  bar(pending({ problem: 'The timeline changed.' }))
  expect(screen.queryByLabelText(/Preview of the look/)).toBeNull()
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Discard' })).toBeEnabled()
})

test('an applied look shows on the timeline, in its own lane, by request', () => {
  render(<TimelineView state={pending().state} duration={10} />)
  const span = screen.getByTitle(
    'look "make it look like old film", in the export only (op_1, r_1): 0:00–end',
  )
  expect(span).toHaveStyle({ left: '0%', width: '100%' })
  expect(screen.getByText('Look')).toBeInTheDocument()
})

test('a state from before looks (schema_version 1) has no Look lane', () => {
  const { looks: _, ...old } = state
  render(<TimelineView state={{ ...old, schema_version: 1 }} duration={10} />)
  expect(screen.queryByText('Look')).toBeNull()
})
