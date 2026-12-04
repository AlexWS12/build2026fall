// F-66: what was pointed at in the player shows above the request box.
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { ChatPanel } from './ChatPanel'

function panel(props: Partial<Parameters<typeof ChatPanel>[0]> = {}) {
  const onSend = vi.fn()
  const onClearSelection = vi.fn()
  render(
    <ChatPanel
      entries={[]}
      disabled={false}
      busy={null}
      onSend={onSend}
      onClearSelection={onClearSelection}
      {...props}
    />,
  )
  return { onSend, onClearSelection }
}

test('nothing is shown when nothing is pointed at', () => {
  panel()
  expect(screen.queryByRole('status')).toBeNull()
})

test('a pointed-at box is shown with its time and can be taken back', () => {
  const { onClearSelection } = panel({ selection: { t: 12, box: [0.1, 0.1, 0.5, 0.6] } })
  expect(screen.getByRole('status')).toHaveTextContent('Pointing at a box at 0:12')
  fireEvent.click(screen.getByRole('button', { name: 'Stop pointing at it' }))
  expect(onClearSelection).toHaveBeenCalled()
})

test('a click reads as what you clicked', () => {
  panel({ selection: { t: 3, point: [0.5, 0.5] } })
  expect(screen.getByRole('status')).toHaveTextContent('Pointing at what you clicked at 0:03')
})

test('after cuts the pointed-at time reads on screen, as the player clock does (dry run 3)', () => {
  const cut = { schema_version: 1, masks: {}, reviewed: {}, mutes: [], audio_filters: [], rules: [] }
  panel({
    selection: { t: 6, point: [0.5, 0.5] },
    state: { ...cut, cuts: [{ start: 1, end: 2 }] },
  })
  expect(screen.getByRole('status')).toHaveTextContent('Pointing at what you clicked at 0:05')
})

test("a generated look's preview path is a real link (dry run 5, bug 3)", () => {
  const url = '/api/projects/prj_1/exports/export_ab12.mp4'
  panel({
    entries: [
      {
        kind: 'agent',
        id: 'a1',
        requestId: 'r1',
        status: 'not_applied',
        text:
          "Here's a preview of a generated look for that (the first 3.7 seconds, silent, with your " +
          `masks): ${url}. Generated looks can't be added to the timeline yet, so it isn't applied ` +
          '(code abc, stub). Nothing was changed.',
        steps: [],
      },
    ],
  })
  const link = screen.getByRole('link', { name: 'open the preview' })
  expect(link).toHaveAttribute('href', url)
  expect(link).toHaveAttribute('target', '_blank')
  expect(link.closest('li')).toHaveTextContent('with your masks): open the preview. Generated looks')
})

test('a reply without a preview path stays plain text', () => {
  panel({
    entries: [{ kind: 'agent', id: 'a1', requestId: 'r1', status: 'applied', text: 'Muted 0:00–0:05.', steps: [] }],
  })
  expect(screen.queryByRole('link')).toBeNull()
  expect(screen.getByText('Muted 0:00–0:05.')).toBeInTheDocument()
})
