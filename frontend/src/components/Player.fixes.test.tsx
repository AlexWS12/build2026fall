import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import type { TimelineState, Track } from '../api/types'
import { moveBox, MIN_SIDE, nudgeBox, NUDGE } from './boxEdit'
import { Player } from './Player'
import { correctedFrom, trackNames } from './timeline'

// F-42 hand fixes: with a mask selected, switch its effect or move its box on this frame.

const track = (id: string, box: [number, number, number, number]): Track => ({
  track_id: id,
  label: 'face',
  source: 'detector',
  keyframes: [{ t: 0, box, conf: 0.9, state: 'detected' }],
})

const tracks = [track('trk_face', [0.4, 0.4, 0.6, 0.6])]
const state: TimelineState = {
  schema_version: 1,
  masks: {
    trk_face: [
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

// jsdom lays nothing out: give every element a 100x100 box, so clientX/Y are percent.
let rect: ReturnType<typeof vi.spyOn>
beforeEach(() => {
  rect = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
    x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100,
    toJSON: () => ({}),
  } as DOMRect) // prettier-ignore
})
afterEach(() => rect.mockRestore())

function setup({ editable = true, previewWaiting = false } = {}) {
  const onRemoveMasks = vi.fn()
  const onMaskEffect = vi.fn()
  const onCorrectBox = vi.fn()
  render(
    <Player
      src="blob:video"
      state={state}
      tracks={tracks}
      onDuration={() => {}}
      onRemoveMasks={onRemoveMasks}
      onMaskEffect={onMaskEffect}
      onCorrectBox={onCorrectBox}
      editable={editable}
      previewWaiting={previewWaiting}
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
    clientX: 50,
    clientY: 50,
  })
  return { onRemoveMasks, onMaskEffect, onCorrectBox }
}

const bar = () => screen.getByRole('group', { name: 'Selected mask' })

describe('changing the effect', () => {
  test('the selected mask shows its effect, and another one is sent as a hand edit', () => {
    const { onMaskEffect } = setup()
    const effects = within(bar()).getByRole('group', { name: 'Effect' })
    expect(within(effects).getByRole('button', { name: 'Blur' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )

    fireEvent.click(within(effects).getByRole('button', { name: 'Black box' }))

    expect(onMaskEffect).toHaveBeenCalledWith(['trk_face'], 'box', 'face 1')
    expect(bar()).toBeInTheDocument() // still selected, to try another
  })

  test('Remove (F-16) is one of the effects, sent like the others', () => {
    const { onMaskEffect } = setup()
    const effects = within(bar()).getByRole('group', { name: 'Effect' })
    fireEvent.click(within(effects).getByRole('button', { name: 'Remove' }))
    expect(onMaskEffect).toHaveBeenCalledWith(['trk_face'], 'remove', 'face 1')
  })

  test('the effect it already has sends nothing', () => {
    const { onMaskEffect } = setup()
    fireEvent.click(within(bar()).getByRole('button', { name: 'Blur' }))
    expect(onMaskEffect).not.toHaveBeenCalled()
  })

  test('while something else is in flight or a preview waits, the buttons wait too', () => {
    setup({ editable: false, previewWaiting: true })
    for (const name of ['Blur', 'Pixelate', 'Black box', 'Move box']) {
      expect(within(bar()).getByRole('button', { name })).toBeDisabled()
    }
    expect(bar()).toHaveTextContent('Apply or discard the preview first.')
  })
})

describe('moving the box', () => {
  test('Move box opens the editor on the box, a drag moves it, and Save sends it', () => {
    const { onCorrectBox } = setup()
    fireEvent.click(within(bar()).getByRole('button', { name: 'Move box' }))

    const editor = screen.getByTestId('box-editor')
    expect(screen.getByRole('group', { name: 'Correct the box' })).toBeInTheDocument()
    // The masks aren't clickable under the editor.
    expect(screen.queryByRole('button', { name: /Select the mask/ })).not.toBeInTheDocument()

    fireEvent.pointerDown(editor, { button: 0, pointerId: 1, clientX: 50, clientY: 50 })
    fireEvent.pointerMove(editor, { pointerId: 1, clientX: 30, clientY: 60 })
    fireEvent.pointerUp(editor, { pointerId: 1, clientX: 30, clientY: 60 })
    fireEvent.click(screen.getByRole('button', { name: 'Save box' }))

    expect(onCorrectBox).toHaveBeenCalledTimes(1)
    const [correction, label] = onCorrectBox.mock.calls[0]
    expect(label).toBe('face 1')
    expect(correction.track_id).toBe('trk_face')
    expect(correction.t).toBe(0)
    correction.box.forEach((v: number, i: number) =>
      expect(v).toBeCloseTo([0.2, 0.5, 0.4, 0.7][i]),
    )
    expect(screen.queryByTestId('box-editor')).not.toBeInTheDocument()
  })

  test('a corner resizes it', () => {
    const { onCorrectBox } = setup()
    fireEvent.click(within(bar()).getByRole('button', { name: 'Move box' }))
    const corner = screen.getByTestId('grip-se')

    fireEvent.pointerDown(corner, { button: 0, pointerId: 1, clientX: 60, clientY: 60 })
    fireEvent.pointerMove(corner, { pointerId: 1, clientX: 80, clientY: 90 })
    fireEvent.pointerUp(corner, { pointerId: 1 })
    fireEvent.click(screen.getByRole('button', { name: 'Save box' }))

    const [{ box }] = onCorrectBox.mock.calls[0]
    box.forEach((v: number, i: number) => expect(v).toBeCloseTo([0.4, 0.4, 0.8, 0.9][i]))
  })

  test('Esc or Cancel goes back to the selection without sending, and Delete removes nothing', () => {
    const { onCorrectBox, onRemoveMasks } = setup()
    fireEvent.click(within(bar()).getByRole('button', { name: 'Move box' }))

    fireEvent.keyDown(window, { key: 'Delete' })
    expect(onRemoveMasks).not.toHaveBeenCalled()
    fireEvent.keyDown(window, { key: 'Escape' })

    expect(screen.queryByTestId('box-editor')).not.toBeInTheDocument()
    expect(bar()).toHaveTextContent('face 1 selected')
    fireEvent.click(within(bar()).getByRole('button', { name: 'Move box' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(bar()).toBeInTheDocument()
    expect(onCorrectBox).not.toHaveBeenCalled()
  })

  test('arrow keys move the box, and with Shift they resize it', () => {
    const { onCorrectBox } = setup()
    fireEvent.click(within(bar()).getByRole('button', { name: 'Move box' }))
    const editor = screen.getByTestId('box-editor')

    fireEvent.keyDown(editor, { key: 'ArrowRight' })
    fireEvent.keyDown(editor, { key: 'ArrowDown', shiftKey: true })
    fireEvent.click(screen.getByRole('button', { name: 'Save box' }))

    const [{ box }] = onCorrectBox.mock.calls[0]
    box.forEach((v: number, i: number) => expect(v).toBeCloseTo([0.41, 0.4, 0.61, 0.61][i]))
  })

  test('without a handler there is no Move box and no effect buttons', () => {
    render(
      <Player
        src="blob:video"
        state={state}
        tracks={tracks}
        onDuration={() => {}}
        onRemoveMasks={() => {}}
        editable
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
      clientX: 50,
      clientY: 50,
    })
    expect(within(bar()).queryByRole('button', { name: 'Move box' })).not.toBeInTheDocument()
    expect(within(bar()).queryByRole('group', { name: 'Effect' })).not.toBeInTheDocument()
  })
})

describe('box geometry', () => {
  const box: [number, number, number, number] = [0.4, 0.4, 0.6, 0.6]

  test('a moved box stays inside the picture', () => {
    expect(moveBox(box, 'move', [0.5, 0.5], [1, 1])).toEqual([0.8, 0.8, 1, 1])
    const left = moveBox(box, 'move', [0.5, 0.5], [0, 0.5])
    left.forEach((v, i) => expect(v).toBeCloseTo([0, 0.4, 0.2, 0.6][i]))
  })

  test('a corner never makes the box smaller than MIN_SIDE or turns it inside out', () => {
    const [x1, y1, x2, y2] = moveBox(box, 'nw', [0.4, 0.4], [0.9, 0.9])
    expect(x2 - x1).toBeCloseTo(MIN_SIDE)
    expect(y2 - y1).toBeCloseTo(MIN_SIDE)
    expect([x2, y2]).toEqual([0.6, 0.6])
  })

  test('drawing elsewhere makes a new box, and a click leaves it alone', () => {
    expect(moveBox(box, 'draw', [0.9, 0.1], [0.7, 0.3])).toEqual([0.7, 0.1, 0.9, 0.3])
    expect(moveBox(box, 'draw', [0.1, 0.1], [0.105, 0.105])).toBe(box)
  })

  test('only arrow keys nudge', () => {
    expect(nudgeBox(box, 'Enter', false)).toBeNull()
    nudgeBox(box, 'ArrowUp', false)!.forEach((v, i) =>
      expect(v).toBeCloseTo([0.4, 0.4 - NUDGE, 0.6, 0.6 - NUDGE][i]),
    )
  })
})

describe('dry run 4', () => {
  const withEffect = (type: 'blur' | 'pixelate' | 'box' | 'remove'): TimelineState => ({
    ...state,
    masks: { trk_face: [{ ...state.masks.trk_face[0], effect: { type, padding: 0, strength: null } }] },
  })

  function selectIn(props: Partial<Parameters<typeof Player>[0]>) {
    const onCorrectBox = vi.fn()
    render(
      <Player
        src="blob:video"
        state={state}
        tracks={tracks}
        onDuration={() => {}}
        onRemoveMasks={() => {}}
        onMaskEffect={() => {}}
        onCorrectBox={onCorrectBox}
        editable
        {...props}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
      clientX: 50,
      clientY: 50,
    })
    return { onCorrectBox }
  }

  test.each([
    ['blur', 'Remove blur'],
    ['pixelate', 'Remove pixelation'],
    ['box', 'Remove black box'],
    ['remove', 'Bring back'],
  ] as const)('the remove button names the %s effect (bug 4)', (type, name) => {
    selectIn({ state: withEffect(type) })
    expect(within(bar()).getByRole('button', { name })).toBeEnabled()
  })

  test('a removed target (F-16) is drawn marked, since only the export fills it', () => {
    selectIn({ state: withEffect('remove') })
    const mask = screen.getByRole('button', { name: 'Select the mask on face 1' })
    expect(mask.className).toMatch(/remove/)
    expect(within(within(bar()).getByRole('group', { name: 'Effect' })).getByRole('button', {
      name: 'Remove',
    })).toHaveAttribute('aria-pressed', 'true')
  })

  // Seen at 0 s and 3 s only: lost in between, where the server refuses a correction.
  const gappy: Track = {
    ...tracks[0],
    keyframes: [
      { t: 0, box: [0.4, 0.4, 0.6, 0.6], conf: 0.9, state: 'detected' },
      { t: 3, box: [0.4, 0.4, 0.6, 0.6], conf: 0.9, state: 'detected' },
    ],
  }

  function at(seconds: number) {
    const video = document.querySelector('video') as HTMLVideoElement
    video.currentTime = seconds
    fireEvent.timeUpdate(video)
  }

  test('inside a long detector gap Move box is off and says why up front (bug 6)', () => {
    render(
      <Player
        src="blob:video"
        state={{ ...state, cuts: [{ start: 0, end: 0.5 }] }}
        tracks={[gappy]}
        onDuration={() => {}}
        onRemoveMasks={() => {}}
        onCorrectBox={() => {}}
        editable
      />,
    )
    at(1.5)
    fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
      clientX: 50,
      clientY: 50,
    })

    expect(within(bar()).getByRole('button', { name: 'Move box' })).toBeDisabled()
    // On-screen times: the first half second is cut.
    expect(bar()).toHaveTextContent('The target was lost from 0:00 to 0:02.5')
    expect(screen.queryByTestId('box-editor')).not.toBeInTheDocument()
  })

  test('on a keyframe at the edge of the gap Move box still works', () => {
    const { onCorrectBox } = selectIn({ tracks: [gappy] })
    expect(within(bar()).getByRole('button', { name: 'Move box' })).toBeEnabled()
    expect(bar()).not.toHaveTextContent('was lost')
    fireEvent.click(within(bar()).getByRole('button', { name: 'Move box' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save box' }))
    expect(onCorrectBox).toHaveBeenCalledTimes(1)
  })
})

describe('names of corrected boxes', () => {
  test('a corrected copy keeps the name of the track it corrects', () => {
    const names = trackNames([
      track('trk_a', [0, 0, 0.1, 0.1]),
      track('trk_b', [0, 0, 0.1, 0.1]),
      track('trk_a.fix_1', [0, 0, 0.1, 0.1]),
      track('usr_c', [0, 0, 0.1, 0.1]),
    ])
    expect(Object.fromEntries(names)).toEqual({
      trk_a: 'face 1',
      trk_b: 'face 2',
      'trk_a.fix_1': 'face 1',
      usr_c: 'face 3',
    })
  })

  test('a copy whose track is gone is named like any other track', () => {
    const names = trackNames([track('trk_a.fix_1', [0, 0, 0.1, 0.1])])
    expect(names.get('trk_a.fix_1')).toBe('face 1')
    expect(correctedFrom('trk_a.fix_1')).toBe('trk_a')
    expect(correctedFrom('trk_a')).toBe('trk_a')
  })
})
