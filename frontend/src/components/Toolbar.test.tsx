import { fireEvent, render, screen } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { describe, expect, test } from 'vitest'
import type { HistoryReply } from '../api/types'
import { Toolbar } from './Toolbar'
import { namedIssue } from './timeline'

const history: HistoryReply = {
  requests: [
    {
      request_id: 'r_1',
      source: 'agent',
      status: 'applied',
      kinds: ['mute'],
      text: 'mute the first 5 seconds',
      reply: null,
    },
  ],
  can_undo: true,
  can_redo: false,
}

const noop = () => {}

function renderToolbar(props: Partial<ComponentProps<typeof Toolbar>> = {}) {
  return render(
    <Toolbar
      history={history}
      canUndo
      canRedo={false}
      canExport
      exporting={false}
      exported={{ kind: 'none' }}
      onUndo={noop}
      onRedo={noop}
      onExport={noop}
      {...props}
    />,
  )
}

const openHistory = () => fireEvent.click(screen.getByRole('button', { name: 'History' }))
const panel = () => screen.queryByRole('region', { name: 'Request history' })

describe('Toolbar history list', () => {
  test('stays open on a press on Undo or Redo, to watch it change', () => {
    renderToolbar()
    openHistory()
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Undo' }))
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Redo' }))
    expect(panel()).toBeInTheDocument()
  })

  test('marks "Undo next" only while the Undo button is enabled', () => {
    const { rerender } = renderToolbar({ canUndo: false })
    openHistory()
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    expect(screen.queryByText('Undo next')).not.toBeInTheDocument()

    rerender(
      <Toolbar
        history={history}
        canUndo
        canRedo={false}
        canExport
        exporting={false}
        exported={{ kind: 'none' }}
        onUndo={noop}
        onRedo={noop}
        onExport={noop}
      />,
    )
    expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled()
    expect(screen.getByText('Undo next')).toBeInTheDocument()
  })

  test('the History button looks like Undo and draws its icon as a line', () => {
    renderToolbar()
    const undo = screen.getByRole('button', { name: 'Undo' })
    const historyButton = screen.getByRole('button', { name: 'History' })
    expect(historyButton).toHaveClass(undo.className)
    expect(historyButton.querySelector('svg')).toHaveAttribute('fill', 'none')
    expect(historyButton.querySelector('svg')).toHaveAttribute('stroke', 'currentColor')
  })

  test('closes on a press on Export', () => {
    renderToolbar()
    openHistory()
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Export' }))
    expect(panel()).not.toBeInTheDocument()
  })
})

test('export spots to check name the track the way the timeline does', () => {
  const names = new Map([['trk_99025415_5', 'face 3']])
  expect(namedIssue('trk_99025415_5: lost, so its nearest known box stays masked (0:13.7–0:13.8)', names)).toBe(
    'face 3: lost, so its nearest known box stays masked (0:13.7–0:13.8)',
  )
  expect(namedIssue('trk_unknown: lost (0:01–0:02)', names)).toBe('trk_unknown: lost (0:01–0:02)')
})

describe('the spots to check never stay over the player (bug C)', () => {
  const exported = {
    kind: 'ready' as const,
    stale: true,
    result: {
      name: 'export_1.mp4',
      url: '/api/projects/p/exports/export_1.mp4',
      duration: 16.2,
      issues: ['trk_1: lost, so its nearest known box stays masked (0:03.7–0:20)'],
    },
  }
  const list = () => screen.getByText('1 spot to check').closest('details') as HTMLDetailsElement

  test('a click anywhere else closes the open list', () => {
    renderToolbar({ exported })
    list().open = true
    fireEvent.pointerDown(document.body)
    expect(list().open).toBe(false)
  })

  test('a click inside the list leaves it open, and Escape closes it', () => {
    renderToolbar({ exported })
    list().open = true
    fireEvent.pointerDown(screen.getByText(/stays masked/))
    expect(list().open).toBe(true)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(list().open).toBe(false)
  })

  test('the short labels keep their full names for screen readers and in a tooltip', () => {
    renderToolbar({ exported })
    expect(screen.getByRole('link', { name: 'Download export (0:16)' })).toBeInTheDocument()
    expect(screen.getByText('Out of date')).toHaveAttribute(
      'title',
      'The timeline changed since this export. Export again for the current edit.',
    )
  })
})

describe('Toolbar burn-in captions (F-61)', () => {
  const box = () => screen.getByRole('checkbox', { name: 'Burn in captions' })
  const exportButton = () => screen.getByRole('button', { name: 'Export' })

  test('is off by default, and Export renders without captions', () => {
    const calls: boolean[] = []
    renderToolbar({ canBurnCaptions: true, onExport: (burn) => calls.push(burn) })
    expect(box()).not.toBeChecked()
    fireEvent.click(exportButton())
    expect(calls).toEqual([false])
  })

  test('ticked, Export asks for the captions to be burned in', () => {
    const calls: boolean[] = []
    renderToolbar({ canBurnCaptions: true, onExport: (burn) => calls.push(burn) })
    fireEvent.click(box())
    fireEvent.click(exportButton())
    expect(calls).toEqual([true])
  })

  test('is disabled without a transcript, and never sends a burn', () => {
    const calls: boolean[] = []
    renderToolbar({ canBurnCaptions: false, onExport: (burn) => calls.push(burn) })
    expect(box()).toBeDisabled()
    expect(box()).not.toBeChecked()
    fireEvent.click(exportButton())
    expect(calls).toEqual([false])
  })
})
