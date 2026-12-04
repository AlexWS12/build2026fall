// F-14: click or draw a box to target, in the player.
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, test, vi } from 'vitest'
import type { TimelineState, Track } from '../api/types'
import { Player } from './Player'
import { TargetBar, TargetLayer } from './TargetLayer'
import { currentTracks, lostGapAround, targetsAt } from './targets'

const person: Track = {
  track_id: 'trk_1',
  label: 'person',
  source: 'detector',
  keyframes: [
    { t: 1, box: [0.1, 0.1, 0.3, 0.5], conf: 0.9, state: 'detected' },
    { t: 2, box: [0.2, 0.1, 0.4, 0.5], conf: 0.9, state: 'detected' },
  ],
}

const drawn: Track = {
  track_id: 'usr_1',
  label: 'object',
  source: 'user',
  keyframes: [{ t: 5, box: [0.6, 0.6, 0.8, 0.8], conf: 1, state: 'user' }],
}

/** jsdom lays nothing out: give the layer a 200 × 100 box at (0, 0). */
function sized(element: Element) {
  element.getBoundingClientRect = () =>
    ({ left: 0, top: 0, width: 200, height: 100, right: 200, bottom: 100 }) as DOMRect
  return element
}

function layer(props: Partial<Parameters<typeof TargetLayer>[0]> = {}) {
  const onPoint = vi.fn()
  const onBox = vi.fn()
  render(
    <TargetLayer tracks={[person, drawn]} time={1.5} onPoint={onPoint} onBox={onBox} {...props} />,
  )
  const surface = sized(screen.getByRole('application'))
  return { surface, onPoint, onBox }
}

function drag(surface: Element, from: [number, number], to: [number, number]) {
  fireEvent.pointerDown(surface, { button: 0, pointerId: 1, clientX: from[0], clientY: from[1] })
  fireEvent.pointerMove(surface, { pointerId: 1, clientX: to[0], clientY: to[1] })
  fireEvent.pointerUp(surface, { pointerId: 1, clientX: to[0], clientY: to[1] })
}

describe('targetsAt', () => {
  test('lists what is on screen, with its box then', () => {
    const [{ track, box }] = targetsAt([person, drawn], 1.5)
    expect(track.track_id).toBe('trk_1')
    expect(box[0]).toBeCloseTo(0.15)
  })

  test('a target is still listed a moment past its keyframes, not long after', () => {
    expect(targetsAt([person], 0.6).map((t) => t.track.track_id)).toEqual(['trk_1'])
    expect(targetsAt([person], 2.4).map((t) => t.track.track_id)).toEqual(['trk_1'])
    expect(targetsAt([person], 3)).toEqual([])
  })

  test('the middle of a long gap between keyframes is not on screen, as on the server', () => {
    // #50 review: keyframes 2 s apart (more than MAX_GAP_SECONDS). The server's TrackPath
    // marks the box lost more than HOLD_SECONDS from either side, so a click there is refused.
    const gappy: Track = {
      ...person,
      keyframes: [
        { t: 2, box: [0.1, 0.1, 0.3, 0.5], conf: 0.9, state: 'detected' },
        { t: 4, box: [0.2, 0.1, 0.4, 0.5], conf: 0.9, state: 'detected' },
      ],
    }
    expect(targetsAt([gappy], 3)).toEqual([])
    expect(targetsAt([gappy], 2.4).map((t) => t.track.track_id)).toEqual(['trk_1'])
    expect(targetsAt([gappy], 3.6).map((t) => t.track.track_id)).toEqual(['trk_1'])
  })
})

describe('TargetLayer', () => {
  test('outlines and names the targets on screen now', () => {
    const { surface } = layer()
    const outlines = surface.querySelectorAll('[data-track]')
    expect([...outlines].map((o) => o.getAttribute('data-track'))).toEqual(['trk_1'])
    expect(outlines[0]).toHaveTextContent('person')
  })

  test('a click sends the point, normalized', () => {
    const { surface, onPoint, onBox } = layer()
    drag(surface, [50, 30], [50, 30])
    expect(onPoint).toHaveBeenCalledWith([0.25, 0.3])
    expect(onBox).not.toHaveBeenCalled()
  })

  test('a tiny wobble is still a click', () => {
    const { surface, onPoint, onBox } = layer()
    drag(surface, [50, 30], [51, 30.5])
    expect(onPoint).toHaveBeenCalledWith([0.25, 0.3])
    expect(onBox).not.toHaveBeenCalled()
  })

  test('a long, thin drag is a box, not a click', () => {
    // #50 review: 0.6 wide and 0.008 high, like a licence plate in a wide shot.
    const { surface, onPoint, onBox } = layer()
    drag(surface, [20, 50], [140, 50.8])
    expect(onPoint).not.toHaveBeenCalled()
    const [[box]] = onBox.mock.calls
    expect(box[0]).toBeCloseTo(0.1)
    expect(box[2]).toBeCloseTo(0.7)
    expect(box[3] - box[1]).toBeCloseTo(0.008)
  })

  test('a drag sends the box, whichever way it was drawn', () => {
    const { surface, onBox } = layer()
    drag(surface, [150, 80], [100, 40]) // up and to the left
    expect(onBox).toHaveBeenCalledWith([0.5, 0.4, 0.75, 0.8])
  })

  test('shows the box while it is drawn', () => {
    const { surface } = layer()
    fireEvent.pointerDown(surface, { button: 0, pointerId: 1, clientX: 20, clientY: 10 })
    fireEvent.pointerMove(surface, { pointerId: 1, clientX: 120, clientY: 60 })
    expect(screen.getByTestId('drawing')).toHaveStyle({ left: '10%', top: '10%', width: '50%' })
    fireEvent.pointerUp(surface, { pointerId: 1, clientX: 120, clientY: 60 })
    expect(screen.queryByTestId('drawing')).toBeNull()
  })

  test('a drag past the picture stays inside it', () => {
    const { surface, onBox } = layer()
    drag(surface, [180, 50], [260, 140])
    expect(onBox).toHaveBeenCalledWith([0.9, 0.5, 1, 1])
  })

  test('takes nothing while busy', () => {
    const { surface, onPoint, onBox } = layer({ disabled: true })
    drag(surface, [50, 30], [50, 30])
    drag(surface, [10, 10], [100, 80])
    expect(onPoint).not.toHaveBeenCalled()
    expect(onBox).not.toHaveBeenCalled()
  })

  test('after Move box, one "person 1" is outlined: the copy carrying the masks (dry run 4)', () => {
    const copy: Track = { ...person, track_id: 'trk_1.fix_a', source: 'user' }
    const outlined = (masked: Set<string>) => {
      const { surface } = layer({ tracks: [person, copy], masked })
      const shown = [...surface.querySelectorAll('[data-track]')].map((o) => [
        o.getAttribute('data-track'),
        o.textContent,
      ])
      cleanup()
      return shown
    }
    expect(outlined(new Set(['trk_1.fix_a']))).toEqual([['trk_1.fix_a', 'person 1']])
    // After an undo the masks are back on the original: that one is outlined.
    expect(outlined(new Set(['trk_1']))).toEqual([['trk_1', 'person 1']])
  })
})

describe('currentTracks', () => {
  const copy = (id: string): Track => ({ ...person, track_id: id })

  test('keeps the newest of a family that carries a mask, else the newest, and every other track', () => {
    const tracks = [person, drawn, copy('trk_1.fix_a'), copy('trk_1.fix_b')]
    const ids = (masked: string[]) => currentTracks(tracks, new Set(masked)).map((t) => t.track_id)
    expect(ids(['trk_1.fix_a'])).toEqual(['usr_1', 'trk_1.fix_a'])
    expect(ids([])).toEqual(['usr_1', 'trk_1.fix_b'])
    expect(currentTracks([person, drawn], new Set()).map((t) => t.track_id)).toEqual(['trk_1', 'usr_1'])
  })
})

describe('lostGapAround', () => {
  const gappy: Track = {
    ...person,
    keyframes: [
      { t: 0, box: [0.1, 0.1, 0.3, 0.5], conf: 0.9, state: 'detected' },
      { t: 0.5, box: [0.1, 0.1, 0.3, 0.5], conf: 0.9, state: 'detected' },
      { t: 3, box: [0.1, 0.1, 0.3, 0.5], conf: 0.9, state: 'detected' },
    ],
  }

  test('finds a gap longer than MAX_GAP_SECONDS, like the server', () => {
    expect(lostGapAround(gappy, 1.5)).toEqual([0.5, 3])
    expect(lostGapAround(gappy, 0.25)).toBeNull() // between close keyframes
    expect(lostGapAround(gappy, 3)).toBeNull() // on the keyframe after it
    expect(lostGapAround(gappy, 4)).toBeNull() // past the last
  })
})

describe('TargetBar', () => {
  test('picks the effect and leaves target mode', () => {
    const onEffect = vi.fn()
    const onDone = vi.fn()
    render(<TargetBar effect="blur" busy={false} onEffect={onEffect} onDone={onDone} />)
    expect(screen.getByRole('button', { name: 'Blur' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Black box' }))
    expect(onEffect).toHaveBeenCalledWith('box')
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(onDone).toHaveBeenCalled()
  })
})

const state: TimelineState = {
  schema_version: 1,
  masks: {},
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}

describe('Player target mode', () => {
  function player(props: Partial<Parameters<typeof Player>[0]> = {}) {
    const onTarget = vi.fn()
    render(
      <Player
        src="/clip.mp4"
        state={state}
        tracks={[person]}
        onDuration={() => {}}
        onTarget={onTarget}
        editable
        {...props}
      />,
    )
    return { onTarget }
  }

  test('has no Target button without a handler', () => {
    player({ onTarget: undefined })
    expect(screen.queryByRole('button', { name: 'Target' })).toBeNull()
  })

  test('the Target button opens the layer; Done and Escape close it', () => {
    player()
    const toggle = screen.getByRole('button', { name: 'Target' })
    expect(screen.queryByRole('application')).toBeNull()
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('application')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('application')).toBeNull()

    fireEvent.click(toggle)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByRole('application')).toBeNull()
  })

  test('a box goes out with the frame time and the effect picked', () => {
    const { onTarget } = player()
    fireEvent.click(screen.getByRole('button', { name: 'Target' }))
    fireEvent.click(screen.getByRole('button', { name: 'Pixelate' }))
    const surface = sized(screen.getByRole('application'))
    const video = document.querySelector('video') as HTMLVideoElement
    video.currentTime = 1.25
    drag(surface, [20, 10], [100, 60])
    expect(onTarget).toHaveBeenCalledWith({
      t: 1.25,
      effect: 'pixelate',
      box: [0.1, 0.1, 0.5, 0.6],
    })
  })

  test('nothing goes out while the project is busy', () => {
    const { onTarget } = player({ editable: false })
    fireEvent.click(screen.getByRole('button', { name: 'Target' }))
    drag(sized(screen.getByRole('application')), [20, 10], [100, 60])
    expect(onTarget).not.toHaveBeenCalled()
    expect(screen.getByText('Working on it…')).toBeInTheDocument()
  })
})

test('the Target bar says it waits for the preview, not that it is working', () => {
  render(<TargetBar effect="blur" busy waiting onEffect={() => {}} onDone={() => {}} />)
  expect(screen.getByText('Apply or discard the preview first.')).toBeInTheDocument()
  expect(screen.queryByText('Working on it…')).toBeNull()
})

// F-66: point at something for the chat instead of masking it now.
describe('Player point out', () => {
  function player(props: Partial<Parameters<typeof Player>[0]> = {}) {
    const onTarget = vi.fn()
    const onSelect = vi.fn()
    const view = render(
      <Player
        src="/clip.mp4"
        state={state}
        tracks={[person]}
        onDuration={() => {}}
        onTarget={onTarget}
        onSelect={onSelect}
        editable
        {...props}
      />,
    )
    return { onTarget, onSelect, view }
  }

  test('a box in Point out goes to the chat, not the server', () => {
    const { onTarget, onSelect } = player()
    fireEvent.click(screen.getByRole('button', { name: 'Target' }))
    fireEvent.click(screen.getByRole('button', { name: 'Point out' }))
    expect(screen.queryByRole('button', { name: 'Pixelate' })).toBeNull() // the chat says how
    const video = document.querySelector('video') as HTMLVideoElement
    video.currentTime = 1.25
    drag(sized(screen.getByRole('application')), [20, 10], [100, 60])
    expect(onSelect).toHaveBeenCalledWith({ t: 1.25, box: [0.1, 0.1, 0.5, 0.6] })
    expect(onTarget).not.toHaveBeenCalled()
  })

  test('pointing out works while the project is busy: nothing goes to the server', () => {
    const { onSelect } = player({ editable: false })
    fireEvent.click(screen.getByRole('button', { name: 'Target' }))
    fireEvent.click(screen.getByRole('button', { name: 'Point out' }))
    drag(sized(screen.getByRole('application')), [20, 10], [100, 60])
    expect(onSelect).toHaveBeenCalled()
  })

  test('without a select handler there is no Point out choice', () => {
    player({ onSelect: undefined })
    fireEvent.click(screen.getByRole('button', { name: 'Target' }))
    expect(screen.queryByRole('button', { name: 'Point out' })).toBeNull()
  })

  test('the pointed-at box is drawn on its frame only', () => {
    const { view } = player({ selection: { t: 0, box: [0.1, 0.1, 0.5, 0.6] } })
    expect(screen.getByTestId('pointed')).toBeInTheDocument()
    view.rerender(
      <Player
        src="/clip.mp4"
        state={state}
        tracks={[person]}
        onDuration={() => {}}
        selection={{ t: 2, box: [0.1, 0.1, 0.5, 0.6] }}
      />,
    )
    expect(screen.queryByTestId('pointed')).toBeNull()
  })
})
