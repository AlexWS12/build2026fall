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
