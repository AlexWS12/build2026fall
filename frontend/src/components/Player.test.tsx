import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { TimelineState, Track } from '../api/types'
import { Player } from './Player'

// F-42: clicking a mask in the preview selects it, and Remove (or Delete) removes it.

const track = (id: string, box: [number, number, number, number]): Track => ({
  track_id: id,
  label: 'face',
  source: 'detector',
  keyframes: [{ t: 0, box, conf: 0.9, state: 'detected' }],
})

const span = (op: string) => ({
  start: 0,
  end: null,
  op_id: op,
  request_id: 'r_1',
  effect: { type: 'blur' as const, padding: 0, strength: null },
})

// A big head box with a small face inside it, both blurred.
const tracks = [track('trk_head', [0.2, 0.2, 0.8, 0.8]), track('trk_face', [0.4, 0.4, 0.6, 0.6])]
const state: TimelineState = {
  schema_version: 1,
  masks: { trk_head: [span('op_1')], trk_face: [span('op_2')] },
  reviewed: {},
  cuts: [],
  mutes: [],
  audio_filters: [],
  rules: [],
}

// jsdom lays nothing out: give every element a 100x100 box, so a click's clientX/Y are percent.
let rect: ReturnType<typeof vi.spyOn>
beforeEach(() => {
  rect = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
    x: 0, y: 0, left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100,
    toJSON: () => ({}),
  } as DOMRect) // prettier-ignore
})
afterEach(() => rect.mockRestore())

function setup(editable = true) {
  const onRemoveMasks = vi.fn()
  render(
    <Player
      src="blob:video"
      state={state}
      tracks={tracks}
      onDuration={() => {}}
      onRemoveMasks={onRemoveMasks}
      editable={editable}
    />,
  )
  return onRemoveMasks
}

test('a click selects the smallest mask under it, and Remove removes that one', () => {
  const onRemoveMasks = setup()
  // Inside both boxes: the face is the smaller one, so it wins over the head box.
  fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
    clientX: 50,
    clientY: 50,
  })

  expect(screen.getByRole('group', { name: 'Selected mask' })).toHaveTextContent('face 2 selected')
  fireEvent.click(screen.getByRole('button', { name: 'Remove blur' }))
  expect(onRemoveMasks).toHaveBeenCalledWith(['trk_face'], 'face 2')
  expect(screen.queryByRole('group', { name: 'Selected mask' })).not.toBeInTheDocument()
})

test('a click on the head box outside the face selects the head box', () => {
  setup()
  fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
    clientX: 25,
    clientY: 25,
  })
  expect(screen.getByRole('group', { name: 'Selected mask' })).toHaveTextContent('face 1 selected')
})

test('Delete removes the selection and Escape clears it', () => {
  const onRemoveMasks = setup()
  const head = screen.getByRole('button', { name: 'Select the mask on face 1' })

  fireEvent.click(head, { clientX: 25, clientY: 25 })
  fireEvent.keyDown(window, { key: 'Escape' })
  expect(screen.queryByRole('group', { name: 'Selected mask' })).not.toBeInTheDocument()

  fireEvent.click(head, { clientX: 25, clientY: 25 })
  fireEvent.keyDown(window, { key: 'Delete' })
  expect(onRemoveMasks).toHaveBeenCalledWith(['trk_head'], 'face 1')
})

test("nothing is removed while another edit is in flight", () => {
  const onRemoveMasks = setup(false)
  fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
    clientX: 25,
    clientY: 25,
  })
  expect(screen.getByRole('button', { name: 'Remove blur' })).toBeDisabled()
  fireEvent.keyDown(window, { key: 'Delete' })
  expect(onRemoveMasks).not.toHaveBeenCalled()
})

test('without a remove handler, masks are just drawn', () => {
  render(<Player src="blob:video" state={state} tracks={tracks} onDuration={() => {}} />)
  expect(screen.queryByRole('button', { name: /Select the mask/ })).not.toBeInTheDocument()
})

test('target mode (F-14) drops the selection, and masks are not selectable under it', () => {
  const onRemoveMasks = vi.fn()
  render(
    <Player
      src="blob:video"
      state={state}
      tracks={tracks}
      onDuration={() => {}}
      onRemoveMasks={onRemoveMasks}
      onTarget={vi.fn()}
      editable
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
    clientX: 25,
    clientY: 25,
  })

  fireEvent.click(screen.getByRole('button', { name: 'Target' }))

  expect(screen.queryByRole('group', { name: 'Selected mask' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Select the mask/ })).not.toBeInTheDocument()
  fireEvent.keyDown(window, { key: 'Delete' })
  expect(onRemoveMasks).not.toHaveBeenCalled()
})

test('Delete while typing in a text box removes nothing', () => {
  const onRemoveMasks = setup()
  fireEvent.click(screen.getByRole('button', { name: 'Select the mask on face 1' }), {
    clientX: 25,
    clientY: 25,
  })
  const box = document.createElement('textarea')
  document.body.append(box)
  fireEvent.keyDown(box, { key: 'Backspace' })
  expect(onRemoveMasks).not.toHaveBeenCalled()
  box.remove()
})

// F-61: a subtitle track and a CC toggle, only when there are subtitles.

test('with subtitles the player has a track and a CC toggle that flips', () => {
  render(<Player src="blob:video" captionsSrc="/c.vtt" captionsLang="fr" onDuration={() => {}} />)
  const video = document.querySelector('video')
  const track = video?.querySelector('track')
  expect(track).toHaveAttribute('src', '/c.vtt')
  expect(track).toHaveAttribute('kind', 'subtitles')
  expect(track).toHaveAttribute('srclang', 'fr')
  const cc = screen.getByRole('button', { name: 'CC' })
  expect(cc).toHaveAttribute('aria-pressed', 'false')
  expect(cc).toHaveAttribute('title', 'Show subtitles')
  fireEvent.click(cc)
  expect(cc).toHaveAttribute('aria-pressed', 'true')
  expect(cc).toHaveAttribute('title', 'Hide subtitles')
})

test('CC is hidden in Original mode and its choice holds when Preview comes back', () => {
  render(
    <Player
      src="blob:video"
      state={state}
      tracks={tracks}
      captionsSrc="/c.vtt"
      onDuration={() => {}}
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'CC' }))
  fireEvent.click(screen.getByRole('button', { name: 'Original' }))
  expect(screen.queryByRole('button', { name: 'CC' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(screen.getByRole('button', { name: 'CC' })).toHaveAttribute('aria-pressed', 'true')
})

test('without subtitles there is no track and no CC button', () => {
  render(<Player src="blob:video" onDuration={() => {}} />)
  expect(document.querySelector('track')).toBeNull()
  expect(screen.queryByRole('button', { name: 'CC' })).toBeNull()
})

test('says so when the browser cannot play the video', () => {
  const { container } = render(<Player src="blob:video" onDuration={() => {}} />)
  expect(screen.queryByRole('alert')).toBeNull()
  fireEvent.error(container.querySelector('video')!)
  expect(screen.getByRole('alert').textContent).toMatch(/can.t play this video.s format/)
})

// F-51: standing rules show in the preview too, next to explicit masks, and can't be clicked.

const faceRule = {
  rule_id: 'rule_1',
  category: 'face',
  except_identities: [],
  effect: { type: 'pixelate' as const, padding: 0, strength: null },
  time_range: null,
}
const ruled: TimelineState = { ...state, rules: [faceRule] }

test('a rule mask is drawn next to the explicit mask on its track, and is not clickable', () => {
  const { container } = render(
    <Player
      src="blob:video"
      state={ruled}
      tracks={tracks}
      analysed
      onDuration={() => {}}
      onRemoveMasks={vi.fn()}
      editable
    />,
  )
  // Two explicit masks (buttons) plus the rule on both faces (spans, not buttons).
  expect(screen.getAllByRole('button', { name: /Select the mask/ })).toHaveLength(2)
  const drawn = container.querySelectorAll('[class*="pixelate"]')
  expect(drawn).toHaveLength(2)
  drawn.forEach((el) => expect(el.tagName).toBe('SPAN'))
})

// F-15: an explicit mask with a shape is clipped to it; a rule's mask stays its box, as in the
// export, which only makes shapes for the tracks the timeline masks by id.

test('only explicit masks are clipped to a shape, and only near its keyframe', () => {
  const shapes = { trk_face: [{ t: 0, image: 'data:image/png;base64,A' }] }
  const { container } = render(
    <Player
      src="blob:video"
      state={ruled}
      tracks={tracks}
      shapes={shapes}
      analysed
      onDuration={() => {}}
    />,
  )
  const clipped = (el: Element) => (el.getAttribute('style') ?? '').includes('base64,A')
  const blurred = Array.from(container.querySelectorAll('[class*="blur"]'))
  const pixelated = Array.from(container.querySelectorAll('[class*="pixelate"]'))
  expect(blurred).toHaveLength(2)
  expect(blurred.filter(clipped)).toHaveLength(1) // the face's, not the head's
  expect(blurred.find(clipped)?.className).toMatch(/shaped/)
  expect(pixelated).toHaveLength(2)
  expect(pixelated.filter(clipped)).toHaveLength(0) // the rule's masks stay boxes
})

test('without being told the video was analysed, a rule covers the whole frame', () => {
  const { container } = render(
    <Player src="blob:video" state={ruled} tracks={tracks} onDuration={() => {}} />,
  )
  const [whole] = Array.from(container.querySelectorAll<HTMLElement>('[class*="pixelate"]'))
  expect(whole).toBeDefined()
  expect(whole.style.inset).toBe('0px') // the whole frame
})
