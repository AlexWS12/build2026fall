import { render, screen } from '@testing-library/react'
import { describe, expect, test } from 'vitest'
import type { TimelineState } from '../api/types'
import { fallbackDuration, fromScreen, toScreen } from './timeline'
import { TimelineView } from './TimelineView'

const empty: TimelineState = {
  schema_version: 1,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}

const blurFirstHalf: TimelineState = {
  ...empty,
  masks: {
    trk_1: [
      {
        start: 0,
        end: 15,
        op_id: 'op_1',
        request_id: 'r_1',
        effect: { type: 'blur', padding: 0.15, strength: null },
      },
    ],
  },
}

test('places spans by source time over the video duration', () => {
  render(<TimelineView state={blurFirstHalf} duration={30} />)
  const span = screen.getByTitle('blur (op_1, r_1): 0:00–0:15')
  expect(span).toHaveStyle({ left: '0%', width: '50%' })
})

test('an open-ended span runs to the end of the video', () => {
  const openEnded: TimelineState = {
    ...empty,
    cuts: [{ start: 20, end: null }],
  }
  render(<TimelineView state={openEnded} duration={40} />)
  expect(screen.getByTitle('cut at 0:20 (source 0:20–end)')).toHaveStyle({ left: '50%', width: '50%' })
})

test('without a duration, fits the latest time in the state', () => {
  expect(fallbackDuration(empty)).toBe(10)
  expect(fallbackDuration(blurFirstHalf)).toBe(17)
})

test('shows a placeholder before there is a state', () => {
  render(<TimelineView state={null} duration={null} />)
  expect(screen.getByText('No edits yet.')).toBeInTheDocument()
})

// --- Lanes appear with edits ---------------------------------------------------------------

test('with no edits there are no lanes, only a row naming the lanes to come', () => {
  render(<TimelineView state={empty} duration={10} />)
  const lanes = screen.getByRole('list', { name: 'Timeline lanes' })
  expect(lanes.children).toHaveLength(1)
  expect(lanes).toHaveTextContent('Edits land here as lanes')
})

test('only kinds with edits get a lane, in the order mask, cut, mute, filter', () => {
  const state: TimelineState = {
    ...blurFirstHalf,
    mutes: [{ start: 2, end: 4, op_id: 'op_2', request_id: 'r_2', speaker: null }],
  }
  render(<TimelineView state={state} duration={30} />)
  const lanes = screen.getByRole('list', { name: 'Timeline lanes' })
  expect(lanes).toHaveTextContent(/Mask.*1 target.*trk_1.*Mute/)
  expect(screen.queryByText('Cut')).not.toBeInTheDocument()
  expect(screen.queryByText('Filter')).not.toBeInTheDocument()
})

test('more than four targets fold into one lane until the viewer opens them', async () => {
  const { fireEvent } = await import('@testing-library/react')
  const span = blurFirstHalf.masks.trk_1[0]
  const masks = Object.fromEntries(
    [1, 2, 3, 4, 5].map((n) => [`trk_${n}`, [{ ...span, op_id: `op_${n}` }]]),
  )
  render(<TimelineView state={{ ...empty, masks }} duration={30} />)
  expect(screen.getByText('5 targets')).toBeInTheDocument()
  expect(screen.getByText('All targets')).toBeInTheDocument()
  expect(screen.queryByText('trk_3')).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Show each' }))
  expect(screen.getByText('trk_3')).toBeInTheDocument()
  expect(screen.queryByText('All targets')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Fold' })).toHaveAttribute('aria-expanded', 'true')
})

test('one mask op on many targets folds into one lane without duplicate keys (dry run 5)', async () => {
  const { vi } = await import('vitest')
  const error = vi.spyOn(console, 'error').mockImplementation(() => {})
  try {
    // "pixelate everyone from 5 seconds to 10 seconds": one op, the same span on every track.
    const span = { ...blurFirstHalf.masks.trk_1[0], start: 5, end: 10 }
    const masks = Object.fromEntries([1, 2, 3, 4, 5].map((n) => [`trk_${n}`, [span]]))
    render(<TimelineView state={{ ...empty, masks }} duration={30} />)
    expect(screen.getByText('All targets')).toBeInTheDocument()
    const keyWarnings = error.mock.calls.filter((args) => args.some((a) => String(a).includes('same key')))
    expect(keyWarnings).toEqual([])
  } finally {
    error.mockRestore()
  }
})

// --- Trim handles --------------------------------------------------------------------------

test('there are no trim handles without onTrim', () => {
  render(<TimelineView state={empty} duration={10} />)
  expect(screen.queryByLabelText('Trim start')).not.toBeInTheDocument()
})

test('moving the handles offers the trim, and Trim sends the kept range', async () => {
  const { fireEvent } = await import('@testing-library/react')
  const { vi } = await import('vitest')
  const onTrim = vi.fn()
  render(<TimelineView state={empty} duration={10} onTrim={onTrim} />)
  expect(screen.getByRole('button', { name: 'Drag to trim' })).toBeDisabled()

  fireEvent.change(screen.getByLabelText('Trim start'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Trim end'), { target: { value: '8' } })
  fireEvent.click(screen.getByRole('button', { name: 'Trim to 0:02–0:08' }))

  expect(onTrim).toHaveBeenCalledWith(2, 8)
})

test('the handles never cross, and Reset puts them back', async () => {
  const { fireEvent } = await import('@testing-library/react')
  render(<TimelineView state={empty} duration={10} onTrim={() => {}} />)
  fireEvent.change(screen.getByLabelText('Trim end'), { target: { value: '4' } })
  fireEvent.change(screen.getByLabelText('Trim start'), { target: { value: '9' } })

  expect(screen.getByLabelText('Trim start')).toHaveValue('3.9')
  fireEvent.click(screen.getByRole('button', { name: 'Reset' }))
  expect(screen.getByLabelText('Trim start')).toHaveValue('0')
  expect(screen.getByLabelText('Trim end')).toHaveValue('10')
})

test('while the project is busy the handles and Trim wait', () => {
  render(<TimelineView state={empty} duration={10} onTrim={() => {}} trimDisabled />)
  expect(screen.getByLabelText('Trim start')).toBeDisabled()
  expect(screen.getByLabelText('Trim end')).toBeDisabled()
})

// --- What was trimmed, and the playhead ---------------------------------------------------

const trimmed: TimelineState = {
  ...empty,
  cuts: [
    { start: 0, end: 2 },
    { start: 8, end: null },
  ],
}

test('keptRange is what the cuts at both ends leave, ignoring cuts in the middle', async () => {
  const { keptRange } = await import('./timeline')
  expect(keptRange(empty, 10)).toEqual([0, 10])
  expect(keptRange(trimmed, 10)).toEqual([2, 8])
  const middle = { ...empty, cuts: [{ start: 4, end: 5 }] }
  expect(keptRange(middle, 10)).toEqual([0, 10])
  const twoAtTheStart = {
    ...empty,
    cuts: [
      { start: 0, end: 1 },
      { start: 1, end: 3 },
    ],
  }
  expect(keptRange(twoAtTheStart, 10)).toEqual([3, 10])
})

test('after a trim the handles sit on what was kept, and say how to get the rest back', () => {
  render(<TimelineView state={trimmed} duration={10} onTrim={() => {}} />)
  expect(screen.getByLabelText('Trim start')).toHaveValue('2')
  expect(screen.getByLabelText('Trim end')).toHaveValue('8')
  expect(screen.getByText('Kept source 0:02–0:08. Undo brings the rest back.')).toBeInTheDocument()
})

test('the handles stay inside what was kept: cut footage only comes back with undo', async () => {
  const { fireEvent } = await import('@testing-library/react')
  render(<TimelineView state={trimmed} duration={10} onTrim={() => {}} />)
  fireEvent.change(screen.getByLabelText('Trim start'), { target: { value: '0' } })
  fireEvent.change(screen.getByLabelText('Trim end'), { target: { value: '10' } })
  expect(screen.getByLabelText('Trim start')).toHaveValue('2')
  expect(screen.getByLabelText('Trim end')).toHaveValue('8')

  fireEvent.change(screen.getByLabelText('Trim start'), { target: { value: '3' } })
  // On screen, after the first trim took 0:00-0:02 off (dry run 4): source 3-8 s.
  expect(screen.getByRole('button', { name: 'Trim to 0:01–0:06' })).toBeEnabled()
})

test('the playhead moves with the keyboard', async () => {
  const { fireEvent } = await import('@testing-library/react')
  const { vi } = await import('vitest')
  const onSeek = vi.fn()
  render(<TimelineView state={empty} duration={10} time={4} onSeek={onSeek} />)
  const playhead = screen.getByRole('slider', { name: 'Playhead' })
  expect(playhead).toHaveAttribute('aria-valuenow', '4')

  fireEvent.keyDown(playhead, { key: 'ArrowRight' })
  fireEvent.keyDown(playhead, { key: 'ArrowLeft' })
  fireEvent.keyDown(playhead, { key: 'End' })
  fireEvent.keyDown(playhead, { key: 'Home' })

  expect(onSeek.mock.calls.map(([t]) => t)).toEqual([5, 3, 10, 0])
})

test('pressing and dragging over the timeline moves the playhead until the pointer is let go', async () => {
  const { fireEvent } = await import('@testing-library/react')
  const { vi } = await import('vitest')
  if (!('PointerEvent' in window)) {
    Object.assign(window, { PointerEvent: MouseEvent })
  }
  // The track area is 200 px wide, starting 100 px from the left.
  const rect = vi
    .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockReturnValue({ left: 100, width: 200, top: 0, height: 20, right: 300, bottom: 20, x: 100, y: 0, toJSON: () => ({}) })
  const onSeek = vi.fn()
  render(<TimelineView state={empty} duration={10} time={0} onSeek={onSeek} />)
  const playhead = screen.getByRole('slider', { name: 'Playhead' })

  fireEvent.pointerDown(playhead, { button: 0, clientX: 200, pointerId: 1 })
  fireEvent.pointerMove(playhead, { clientX: 250, pointerId: 1 })
  fireEvent.pointerMove(playhead, { clientX: 400, pointerId: 1 }) // past the end: the end
  fireEvent.pointerUp(playhead, { pointerId: 1 })
  fireEvent.pointerMove(playhead, { clientX: 150, pointerId: 1 }) // not pressed: nothing

  expect(onSeek.mock.calls.map(([t]) => t)).toEqual([5, 7.5, 10])
  rect.mockRestore()
})

test('standing rules are listed in plain words, with their time', () => {
  const ruled: TimelineState = {
    ...empty,
    rules: [
      {
        rule_id: 'rule_1',
        category: 'face',
        except_identities: [],
        effect: { type: 'blur', padding: 0.15, strength: null },
        time_range: null,
      },
      {
        rule_id: 'rule_2',
        category: 'license_plate',
        except_identities: ['id_me'],
        effect: { type: 'box', padding: 0.15, strength: null },
        time_range: { start: 10, end: null },
      },
    ],
  }
  render(<TimelineView state={ruled} duration={30} />)
  expect(
    screen.getByText(
      'Standing rules: blur every face (whole video); black box every license plate except id_me (0:10 on)',
    ),
  ).toBeInTheDocument()
})

// Bug D: a trim, a span or a review item reads the same time as the chat line about it.
test('formatAt keeps tenths and formatTime stays whole for clocks', async () => {
  const { formatAt, formatTime } = await import('./timeline')
  expect(formatAt(2)).toBe('0:02')
  expect(formatAt(1.8)).toBe('0:01.8')
  expect(formatAt(19.04)).toBe('0:19')
  expect(formatAt(59.96)).toBe('1:00')
  expect(formatAt(61.25)).toBe('1:01.3')
  expect(formatTime(8.7)).toBe('0:08')
})

test('the trim labels and span titles keep tenths, like the chat says them', () => {
  const trimmedAtTenths: TimelineState = {
    ...empty,
    cuts: [
      { start: 0, end: 1.8 },
      { start: 19, end: null },
    ],
  }
  render(<TimelineView state={trimmedAtTenths} duration={20} onTrim={() => {}} />)
  expect(screen.getByText('Kept source 0:01.8–0:19. Undo brings the rest back.')).toBeInTheDocument()
  expect(screen.getByTitle('cut at 0:00 (source 0:00–0:01.8)')).toBeInTheDocument()
})

describe('after a cut, times read on screen, as chat reads them (bug 3)', () => {
  const cutTwoToFour: TimelineState = {
    ...empty,
    cuts: [{ start: 2, end: 4 }],
    mutes: [{ start: 6, end: 8, op_id: 'op_2', request_id: 'r_2', speaker: null }],
  }

  test('source and on-screen time convert both ways, like the backend', () => {
    expect(toScreen(cutTwoToFour, 1)).toBe(1)
    expect(toScreen(cutTwoToFour, 3)).toBe(2) // inside the cut: at the cut point
    expect(toScreen(cutTwoToFour, 6)).toBe(4)
    expect(fromScreen(cutTwoToFour, 2)).toBe(4) // at the cut point: the frame after the cut
    expect(fromScreen(cutTwoToFour, 4)).toBe(6)
    const tail: TimelineState = { ...empty, cuts: [{ start: 8, end: null }] }
    expect(fromScreen(tail, 9)).toBe(8)
  })

  test('span titles and the playhead give on-screen times', () => {
    render(<TimelineView state={cutTwoToFour} duration={20} time={6} onSeek={() => {}} />)
    // Still drawn where it is in the source: 6 s of 20.
    expect(screen.getByTitle('mute all audio (op_2, r_2): 0:04–0:06')).toHaveStyle({ left: '30%' })
    expect(screen.getByTitle('cut at 0:02 (source 0:02–0:04)')).toBeInTheDocument()
    expect(screen.getByRole('slider', { name: 'Playhead' })).toHaveAttribute('aria-valuetext', '0:04')
  })

  test('the ruler is labelled in on-screen time up to what the export lasts', () => {
    const { container } = render(<TimelineView state={cutTwoToFour} duration={20} />)
    const labels = [...container.querySelectorAll('[aria-hidden="true"] > span')]
      .map((el) => el.textContent)
      .filter((text) => text && /^\d+:\d\d$/.test(text))
    expect(labels).toEqual(['0:00', '0:04', '0:09', '0:13', '0:18'])
    expect(screen.getByText(/0:18 after cuts/)).toBeInTheDocument()
  })

  test('the summary keeps tenths instead of rounding a length down (old bug D)', () => {
    const cut: TimelineState = { ...empty, cuts: [{ start: 1, end: 2.4 }] }
    render(<TimelineView state={cut} duration={12} />)
    expect(screen.getByText(/0:12 of source, 0:10\.6 after cuts/)).toBeInTheDocument()
  })

  test('the Trim button reads on-screen time, and the kept note says it is source (dry run 4)', async () => {
    const { fireEvent } = await import('@testing-library/react')
    const { vi } = await import('vitest')
    const onTrim = vi.fn()
    render(<TimelineView state={cutTwoToFour} duration={20} onTrim={onTrim} />)
    fireEvent.change(screen.getByLabelText('Trim start'), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText('Trim end'), { target: { value: '10' } })

    // 2-4 s is cut, so source 10 s shows at 0:08; the trim still goes out in source time.
    fireEvent.click(screen.getByRole('button', { name: 'Trim to 0:01–0:08' }))
    expect(onTrim).toHaveBeenCalledWith(1, 10)
  })
})
