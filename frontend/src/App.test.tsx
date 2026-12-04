import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import App from './App'
import type { ApiClient } from './api'
import { ApiError } from './api/client'
import type { HistoryReply, ReviewItem, ReviewReply, TimelineState } from './api/types'
import { createMockClient } from './api/mock'
import { TranscriptPanel } from './components/TranscriptPanel'

const mock = () => createMockClient({ delayMs: 0 })

function upload(name = 'street.mp4') {
  const input = screen.getByLabelText('Video file')
  fireEvent.change(input, { target: { files: [new File(['fake'], name, { type: 'video/mp4' })] } })
}

/** The uploaded video is open, and the analysis the UI starts by itself after an upload is over. */
async function opened(name = 'street') {
  await screen.findByText(name)
  await waitFor(() => expect(screen.queryByText('Analysing the video…')).not.toBeInTheDocument())
}

describe('App shell', () => {
  test('starts on the landing page, with a place to drop a video', () => {
    render(<App api={mock()} />)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Say the edit.')
    expect(screen.getByLabelText('Video file')).toBeEnabled()
  })

  test('renders the three panels once a video is uploaded', async () => {
    render(<App api={mock()} />)
    upload()
    for (const name of ['Player', 'Chat', 'Timeline']) {
      expect(await screen.findByRole('region', { name })).toBeInTheDocument()
    }
  })

  test('shows the backend status from /api/health', async () => {
    const live: ApiClient = {
      ...mock(),
      health: () => Promise.resolve({ status: 'ok', backend: 'stub' }),
    }
    render(<App api={live} />)
    expect(await screen.findByText('Backend: ok (stub)')).toBeInTheDocument()
  })

  test('says when the mock API is answering', async () => {
    render(<App api={mock()} />)
    expect(await screen.findByText('Backend: mock (stub)')).toBeInTheDocument()
  })

  test('says so when the backend is unreachable', async () => {
    const down: ApiClient = { ...mock(), health: () => Promise.reject(new Error('offline')) }
    render(<App api={down} />)
    expect(await screen.findByText('Backend: unreachable')).toBeInTheDocument()
  })

  test('there is no chat until a video is uploaded', () => {
    render(<App api={mock()} />)
    expect(screen.queryByLabelText('Request')).not.toBeInTheDocument()
  })

  test('the logo leads back to the landing page', async () => {
    render(<App api={mock()} />)
    upload()
    await opened()
    fireEvent.click(screen.getByRole('button', { name: 'Back to the start screen' }))
    expect(await screen.findByLabelText('Video file')).toBeInTheDocument()
    expect(screen.queryByLabelText('Request')).not.toBeInTheDocument()
  })

  test('uploading creates a project and draws its timeline', async () => {
    render(<App api={mock()} />)
    upload('street.mp4')

    expect(await screen.findByText('street')).toBeInTheDocument()
    expect(screen.getByLabelText('Request')).toBeEnabled()
    const lanes = within(screen.getByRole('list', { name: 'Timeline lanes' }))
    for (const lane of ['trk_1', 'trk_2', 'Cut', 'Mute', 'Filter']) {
      expect(lanes.getByText(lane)).toBeInTheDocument()
    }
  })

  test('a failed upload shows an error', async () => {
    const failing: ApiClient = {
      ...mock(),
      createProject: () => Promise.reject(new Error('413 too large')),
    }
    render(<App api={failing} />)
    upload()
    expect(await screen.findByRole('alert')).toHaveTextContent('Upload failed: 413 too large')
  })

  test('transcribing shows the transcript with its times', async () => {
    render(<App api={mock()} />)
    upload()
    await opened()
    fireEvent.click(screen.getByRole('button', { name: 'Transcribe' }))

    const segments = within(await screen.findByRole('list', { name: 'Transcript segments' }))
    // The mock's timeline cuts 0:00-0:05, so the line at 1.2 s is cut: on screen at 0:00, struck.
    expect(segments.getByText('0:00.00')).toBeInTheDocument()
    expect(segments.getByText(/Hello there\./)).toHaveAttribute('title', 'Cut: not in the edited video')
  })

  test('a failed transcription shows an error', async () => {
    const failing: ApiClient = {
      ...mock(),
      transcribe: () => Promise.reject(new Error('503')),
    }
    render(<App api={failing} />)
    upload()
    await opened()
    fireEvent.click(screen.getByRole('button', { name: 'Transcribe' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Transcription failed: 503')
  })

  test('chat and leaving the project wait while a transcription runs', async () => {
    // The server holds the project busy (409), and a new project would get the old transcript.
    const pending: ApiClient = { ...mock(), transcribe: () => new Promise(() => {}) }
    render(<App api={pending} />)
    upload()
    const input = await screen.findByLabelText('Request')
    await opened()
    fireEvent.change(input, { target: { value: 'blur faces' } })
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()

    fireEvent.click(screen.getByRole('button', { name: 'Transcribe' }))

    expect(await screen.findByText('Transcribing…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Back to the start screen' })).toBeDisabled()
  })

  test('transcribe waits while a chat request runs', async () => {
    // Started then, the server would refuse it: the project does one thing at a time.
    const api: ApiClient = { ...mock(), sendRequest: () => new Promise(() => {}) }
    render(<App api={api} />)
    upload()
    await opened()
    const button = screen.getByRole('button', { name: 'Transcribe' })
    expect(button).toBeEnabled()

    fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'blur faces' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => expect(button).toBeDisabled())
  })

  test('transcript times round before splitting minutes', () => {
    const at = (start: number) => ({ start, end: start + 1, text: 'hi', words: [] })
    const transcript = { model: 'test', language: 'en', segments: [7.08, 59.997, 119.999].map(at) }
    render(
      <TranscriptPanel
        transcript={transcript}
        disabled={false}
        busy={false}
        error={null}
        onTranscribe={() => {}}
      />,
    )
    const times = within(screen.getByRole('list', { name: 'Transcript segments' }))
    for (const time of ['0:07.08', '1:00.00', '2:00.00']) {
      expect(times.getByText(time)).toBeInTheDocument()
    }
  })

  test('subtitle downloads show only with a transcript and links', () => {
    const at = (start: number) => ({ start, end: start + 1, text: 'hi', words: [] })
    const transcript = { model: 'test', language: 'en', segments: [at(1)] }
    const captions = { srt: '/c?format=srt', vtt: '/c?format=vtt' }
    const panel = (t: typeof transcript | null, c: typeof captions | null) => (
      <TranscriptPanel
        transcript={t}
        disabled={false}
        busy={false}
        error={null}
        captions={c}
        onTranscribe={() => {}}
      />
    )
    const { rerender } = render(panel(transcript, captions))
    expect(screen.getByRole('link', { name: 'Download .srt' })).toHaveAttribute('href', captions.srt)
    expect(screen.getByRole('link', { name: 'Download .vtt' })).toHaveAttribute('href', captions.vtt)
    rerender(panel(null, captions))
    expect(screen.queryByRole('link', { name: 'Download .srt' })).toBeNull()
    rerender(panel(transcript, { srt: '', vtt: '' }))
    expect(screen.queryByRole('link', { name: 'Download .vtt' })).toBeNull()
    rerender(panel({ ...transcript, segments: [] }, captions))
    expect(screen.queryByRole('link', { name: 'Download .srt' })).toBeNull()
  })

  test('sending a request shows it and the reply', async () => {
    render(<App api={mock()} />)
    upload()
    const input = await screen.findByLabelText('Request')
    await opened()

    fireEvent.change(input, { target: { value: 'blur all faces' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    const messages = within(screen.getByRole('list', { name: 'Messages' }))
    expect(messages.getByText('blur all faces')).toBeInTheDocument()
    expect(await messages.findByText(/Got "blur all faces"/)).toBeInTheDocument()
    expect(input).toHaveValue('')
  })
})

describe('App wired to a backend', () => {
  const muted: TimelineState = {
    schema_version: 1,
    masks: {},
    reviewed: {},
    cuts: [],
    mutes: [{ start: 0, end: 5, op_id: 'op_1', request_id: 'r_1', speaker: null }],
    audio_filters: [],
    rules: [],
  }
  const empty: TimelineState = { ...muted, mutes: [] }

  /** A backend that applies one mute, and can undo and redo it. */
  function backend(overrides: Partial<ApiClient> = {}): ApiClient {
    let state = empty
    const history = (): HistoryReply => ({
      requests: [
        {
          request_id: 'r_1',
          source: 'agent',
          status: state === muted ? 'applied' : 'undone',
          kinds: ['mute'],
          text: 'mute the first 5 seconds',
          reply: 'Muted 0:00–0:05.',
        },
      ],
      can_undo: state === muted,
      can_redo: state !== muted,
    })
    return {
      ...mock(),
      health: () => Promise.resolve({ status: 'ok', backend: 'stub' }),
      sendRequest: () => {
        state = muted
        return Promise.resolve({
          request_id: 'r_1',
          status: 'applied',
          reply: 'Muted 0:00–0:05.',
          steps: [{ step_id: 's1', tool: 'mute', args: {}, result: { op_ids: ['op_1'] }, ok: true }],
        })
      },
      getState: () => Promise.resolve(state),
      getHistory: () => Promise.resolve(state === empty ? { requests: [], can_undo: false, can_redo: false } : history()),
      undo: () => {
        state = { ...empty }
        return Promise.resolve(history())
      },
      redo: () => {
        state = muted
        return Promise.resolve(history())
      },
      exportVideo: () =>
        Promise.resolve({
          name: 'export_1.mp4',
          url: '/api/projects/prj_mock/exports/export_1.mp4',
          duration: 15,
          issues: [],
        }),
      ...overrides,
    }
  }

  async function sendMute() {
    upload()
    await opened()
    fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'mute the first 5 seconds' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('Muted 0:00–0:05.')
  }

  test('an applied request shows its reply, its steps and the new timeline', async () => {
    render(<App api={backend()} />)
    await sendMute()

    expect(screen.getByText('1 step')).toBeInTheDocument()
    expect(screen.getByTitle('mute all audio (op_1, r_1): 0:00–0:05')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Redo' })).toBeDisabled()
  })

  test('the trim handles keep a range through the server, and the chat says so', async () => {
    const trim = vi.fn((_id: string, _start: number, _end: number) =>
      Promise.resolve({ requests: [], can_undo: true, can_redo: false }),
    )
    const api = backend({
      trim,
      getProject: () =>
        Promise.resolve({
          info: {
            storage_version: 1,
            project_id: 'prj_mock',
            name: 'street',
            created_at: '2026-11-13T00:00:00Z',
            video: { sha256: 'a'.repeat(64), ext: '.mp4', original_name: 'street.mp4' },
          },
          video: { duration: 10, width: 640, height: 360, fps: 24, has_audio: true },
          analysed: true,
        }),
    })
    render(<App api={api} />)
    upload()
    await opened()

    fireEvent.change(screen.getByLabelText('Trim start'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Trim end'), { target: { value: '8' } })
    fireEvent.click(screen.getByRole('button', { name: 'Trim to 0:02–0:08' }))

    await waitFor(() => expect(trim).toHaveBeenCalledWith('prj_mock', 2, 8))
    expect(await screen.findByText('Trimmed to 0:02–0:08.')).toBeInTheDocument()
  })

  describe('shapes (F-15)', () => {
    const blurred: TimelineState = {
      ...empty,
      masks: {
        trk_1: [
          {
            start: 0,
            end: null,
            op_id: 'op_1',
            request_id: 'r_1',
            effect: { type: 'blur', padding: 0.15, strength: null },
          },
        ],
      },
    }

    test('once something is masked the shapes are asked for, without holding the project', async () => {
      const shapes = { trk_1: [{ t: 0, image: 'data:image/png;base64,A' }] }
      const makeShapes = vi.fn(() => Promise.resolve({ shapes }))
      let masked = false
      const api = backend({
        makeShapes,
        sendRequest: () => {
          masked = true
          return Promise.resolve({
            request_id: 'r_1',
            status: 'applied',
            reply: 'Blurred the face.',
            steps: [],
          })
        },
        getState: () => Promise.resolve(masked ? blurred : empty),
      })
      render(<App api={api} />)
      upload()
      await opened()
      expect(makeShapes).not.toHaveBeenCalled() // nothing masked yet

      fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'blur the face' } })
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      await screen.findByText('Blurred the face.')

      await waitFor(() => expect(makeShapes).toHaveBeenCalledWith('prj_mock'))
      expect(screen.getByLabelText('Request')).toBeEnabled()
    })

    test('a server that cannot make shapes (503) is not asked again', async () => {
      const getShapes = vi.fn(() => Promise.resolve({ shapes: {} }))
      const makeShapes = vi.fn(() => Promise.reject(new ApiError(503, 'no segmenter')))
      const [span] = blurred.masks.trk_1
      const pixelated: TimelineState = {
        ...blurred,
        masks: { trk_1: [{ ...span, effect: { ...span.effect, type: 'pixelate' } }] },
      }
      let state = empty
      const api = backend({
        getShapes,
        makeShapes,
        sendRequest: (_id, text) => {
          state = text.startsWith('pixelate') ? pixelated : blurred
          const reply = `Done: ${text}.`
          return Promise.resolve({ request_id: 'r_1', status: 'applied', reply, steps: [] })
        },
        getState: () => Promise.resolve(state),
      })
      render(<App api={api} />)
      upload()
      await opened()
      for (const [i, text] of ['blur the face', 'pixelate the face'].entries()) {
        fireEvent.change(screen.getByLabelText('Request'), { target: { value: text } })
        fireEvent.click(screen.getByRole('button', { name: 'Send' }))
        await screen.findByText(`Done: ${text}.`)
        // The cached shapes are read again after every change to the masks.
        await waitFor(() => expect(getShapes).toHaveBeenCalledTimes(i + 1))
      }
      expect(makeShapes).toHaveBeenCalledTimes(1)
    })
  })

  test('undo takes the request back and redo restores it', async () => {
    render(<App api={backend()} />)
    await sendMute()

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await screen.findByText('Undid: "mute the first 5 seconds".')).toBeInTheDocument()
    expect(screen.queryByTitle(/mute all audio/)).not.toBeInTheDocument()
    expect(screen.getByText('Undone.')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Redo' }))
    expect(await screen.findByText('Redid: "mute the first 5 seconds".')).toBeInTheDocument()
    expect(screen.getByTitle(/mute all audio/)).toBeInTheDocument()
  })

  test('the history lists the request, and follows undo', async () => {
    render(<App api={backend()} />)
    await sendMute()

    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    const history = within(screen.getByRole('region', { name: 'Request history' }))
    expect(history.getByText('1 request')).toBeInTheDocument()
    expect(history.getByText('mute the first 5 seconds')).toBeInTheDocument()
    expect(history.getByText('Undo next')).toBeInTheDocument()

    // A real press on Undo: the list stays open and changes in place, and Redo would bring it back.
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Undo' }))
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await history.findByText('Redo next')).toBeInTheDocument()
    expect(history.queryByText('Undo next')).not.toBeInTheDocument()

    fireEvent.pointerDown(screen.getByRole('region', { name: 'Player' }))
    expect(screen.queryByRole('region', { name: 'Request history' })).not.toBeInTheDocument()
  })

  test('a request the server fails is reported, and the chat stays usable', async () => {
    const failing = backend({
      sendRequest: () => Promise.reject(new Error('the planner is unavailable; try again.')),
    })
    render(<App api={failing} />)
    upload()
    await opened()
    fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'blur faces' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText(/Request failed: the planner is unavailable/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'again' } })
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })

  test('export offers the file, then marks it stale once the timeline changes', async () => {
    render(<App api={backend()} />)
    upload()
    await opened()

    fireEvent.click(screen.getByRole('button', { name: 'Export' }))
    const link = await screen.findByRole('link', { name: 'Download export (0:15)' })
    expect(link).toHaveAttribute('href', '/api/projects/prj_mock/exports/export_1.mp4')

    fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'mute the first 5 seconds' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Out of date')).toBeInTheDocument()
  })

  test('a failed export says why', async () => {
    const failing = backend({
      exportVideo: () => Promise.reject(new Error("the renderer can't apply audio filters yet")),
    })
    render(<App api={failing} />)
    upload()
    await opened()
    fireEvent.click(screen.getByRole('button', { name: 'Export' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Export failed: the renderer can't apply audio filters yet",
    )
  })

  test('offers projects already on the server, and reopens one', async () => {
    const info = {
      storage_version: 1,
      project_id: 'prj_old',
      name: 'interview',
      created_at: '2026-11-13T00:00:00Z',
      video: { sha256: 'b'.repeat(64), ext: '.mp4', original_name: 'upload.mp4' },
    }
    const stored = backend({
      listProjects: () => Promise.resolve([info]),
      getProject: () =>
        Promise.resolve({
          info,
          video: { duration: 20, width: 640, height: 360, fps: 24, has_audio: true },
          analysed: false,
        }),
      videoUrl: () => '',
    })
    render(<App api={stored} />)
    fireEvent.click(await screen.findByRole('button', { name: 'interview' }))
    expect(await screen.findByText('interview', { selector: 'strong' })).toBeInTheDocument()
    expect(screen.getByLabelText('Request')).toBeEnabled()
  })

  describe('analysing a new video', () => {
    test('an uploaded video is analysed without asking, and the chat says what was found', async () => {
      let done = false
      const analyse = vi.fn(() => {
        done = true
        return Promise.resolve({ analysed: true, tracks: 0 })
      })
      render(<App api={backend({ analyse, getTracks: () => Promise.resolve({ analysed: done, tracks: [] }) })} />)
      upload()
      await opened()
      expect(analyse).toHaveBeenCalledWith('prj_mock')
      expect(await screen.findByText('Analysed the video: 0 targets found.')).toBeInTheDocument()
      expect(screen.getByText(/Analysed · 0 targets/)).toBeInTheDocument()
    })

    test('an analysis made with old thresholds is offered again', async () => {
      let outdated = true
      const analyse = vi.fn(() => {
        outdated = false
        return Promise.resolve({ analysed: true, tracks: 0 })
      })
      const getTracks = () => Promise.resolve({ analysed: true, outdated, tracks: [] })
      render(<App api={backend({ analyse, getTracks })} />)
      upload()
      await opened()
      expect(analyse).not.toHaveBeenCalled() // analysed already: never re-run without asking

      fireEvent.click(await screen.findByRole('button', { name: /Analyse again/ }))

      expect(analyse).toHaveBeenCalledWith('prj_mock')
      expect(await screen.findByText(/Analysed · 0 targets/)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: /Analyse again/ })).not.toBeInTheDocument()
    })

    test("a server that can't analyse is not an error: the header still offers it", async () => {
      const analyse = vi.fn(() => Promise.reject(new ApiError(503, 'no detector here')))
      render(<App api={backend({ analyse })} />)
      upload()
      await opened()
      expect(analyse).toHaveBeenCalledTimes(1)
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
      expect(screen.queryByText('The video could not be analysed.')).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: /Analyse video/ })).toBeEnabled()
    })

    test('an analysis that fails for another reason says so', async () => {
      const analyse = vi.fn(() => Promise.reject(new ApiError(500, "couldn't analyse this project's video")))
      render(<App api={backend({ analyse })} />)
      upload()
      expect(await screen.findByRole('alert')).toHaveTextContent(
        "Analysis failed: couldn't analyse this project's video",
      )
    })

    test('the 503 is only quiet right after an upload: the button reports it', async () => {
      const analyse = vi.fn(() => Promise.reject(new ApiError(503, 'no detector here')))
      render(<App api={backend({ analyse })} />)
      upload()
      await opened()
      fireEvent.click(screen.getByRole('button', { name: /Analyse video/ }))
      expect(await screen.findByRole('alert')).toHaveTextContent('Analysis failed: no detector here')
      expect(analyse).toHaveBeenCalledTimes(2)
    })

    test('reopening a project does not start an analysis', async () => {
      const info = {
        storage_version: 1,
        project_id: 'prj_old',
        name: 'interview',
        created_at: '2026-11-13T00:00:00Z',
        video: { sha256: 'b'.repeat(64), ext: '.mp4', original_name: 'upload.mp4' },
      }
      const analyse = vi.fn(() => Promise.resolve({ analysed: true, tracks: 0 }))
      const stored = backend({
        analyse,
        listProjects: () => Promise.resolve([info]),
        getProject: () =>
          Promise.resolve({
            info,
            video: { duration: 20, width: 640, height: 360, fps: 24, has_audio: true },
            analysed: false,
          }),
        videoUrl: () => '',
      })
      render(<App api={stored} />)
      fireEvent.click(await screen.findByRole('button', { name: 'interview' }))
      expect(await screen.findByText('interview', { selector: 'strong' })).toBeInTheDocument()
      expect(analyse).not.toHaveBeenCalled()
    })
  })

  describe('the review panel', () => {
    const item: ReviewItem = {
      item_id: 'rv_1',
      kind: 'lost',
      track_id: 'trk_1',
      label: 'face',
      start: 2,
      end: 5,
      effect: { type: 'blur', padding: 0.15 },
      op_id: 'op_1',
      request_id: 'r_1',
    }
    const queue = (over: Partial<ReviewReply> = {}): ReviewReply => ({
      analysed: true,
      items: [item],
      held_seconds: 0,
      rules_not_audited: [],
      ...over,
    })

    /** A backend whose queue loses the item once it has been confirmed. */
    function reviewing(over: Partial<ApiClient> = {}) {
      let current = queue()
      const reviewItem = vi.fn((_id: string, _item: string, _action: 'confirm' | 'cut') => {
        current = queue({ items: [] })
        return Promise.resolve(current)
      })
      return { reviewItem, api: backend({ getReview: () => Promise.resolve(current), reviewItem, ...over }) }
    }

    async function open(api: ApiClient) {
      render(<App api={api} />)
      upload()
      await opened()
      return screen.getByRole('region', { name: 'Review' })
    }

    test('lists a stretch with its kind, track and range', async () => {
      const panel = within(await open(reviewing().api))
      const items = within(await panel.findByRole('list', { name: 'Review items' }))
      expect(items.getByText('Target lost')).toBeInTheDocument()
      expect(items.getByText('face')).toBeInTheDocument()
      expect(items.getByText('0:02–0:05')).toBeInTheDocument()
    })

    test('clicking a stretch moves the player to its start', async () => {
      const panel = within(await open(reviewing().api))
      fireEvent.click(await panel.findByRole('button', { name: /Go to 0:02/ }))
      expect(document.querySelector('video')?.currentTime).toBe(2)
    })

    test('confirming sends the action, and the stretch leaves the queue', async () => {
      const { api, reviewItem } = reviewing()
      const panel = within(await open(api))
      fireEvent.click(await panel.findByRole('button', { name: 'Confirm Target lost, face, 0:02–0:05' }))
      await waitFor(() => expect(reviewItem).toHaveBeenCalledWith('prj_mock', 'rv_1', 'confirm'))
      expect(await panel.findByText('Nothing to check.')).toBeInTheDocument()
      expect(panel.queryByRole('list', { name: 'Review items' })).not.toBeInTheDocument()
    })

    test('the Cut button shows how long a stretch it removes', async () => {
      const panel = within(await open(reviewing().api))
      const cut = await panel.findByRole('button', { name: /^Cut 3\.0 s:/ })
      expect(cut).toHaveTextContent('Cut 3.0 s')
    })

    test.each([
      [2, 2.000001, 'Cut <0.1 s'],
      [1, 5.6, 'Cut 4.6 s'],
      [0, 0.05, 'Cut 0.1 s'],
    ])('the Cut button for a stretch of %s to %s reads %s', async (start, end, text) => {
      const api = backend({ getReview: () => Promise.resolve(queue({ items: [{ ...item, start, end }] })) })
      const panel = within(await open(api))
      const cut = await panel.findByRole('button', { name: /^Cut /})
      expect(cut).toHaveTextContent(text)
    })

    test('the buttons wait while the project is busy', async () => {
      const { api } = reviewing({ sendRequest: () => new Promise(() => {}) })
      const panel = within(await open(api))
      const confirm = await panel.findByRole('button', { name: 'Confirm Target lost, face, 0:02–0:05' })
      expect(confirm).toBeEnabled()

      fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'blur faces' } })
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))

      await waitFor(() => expect(confirm).toBeDisabled())
      expect(panel.getByRole('button', { name: 'Cut 3.0 s: Target lost, face, 0:02–0:05' })).toBeDisabled()
    })

    test('an empty queue says so, and mentions held boxes and standing rules', async () => {
      const api = backend({
        getReview: () =>
          Promise.resolve(queue({ items: [], held_seconds: 1.25, rules_not_audited: ['rule_1'] })),
      })
      const panel = within(await open(api))
      expect(await panel.findByText('Nothing to check.')).toBeInTheDocument()
      expect(panel.getByText(/1\.3 s of boxes held/)).toBeInTheDocument()
      expect(
        panel.getByText("Standing rules can't be checked until the video is analysed."),
      ).toBeInTheDocument()
    })

    test('a video that was not analysed says what that means for the masks', async () => {
      const api = backend({ getReview: () => Promise.resolve(queue({ analysed: false, items: [] })) })
      const panel = within(await open(api))
      expect(await panel.findByText(/hasn't been analysed/)).toBeInTheDocument()
      expect(panel.queryByText('Nothing to check.')).not.toBeInTheDocument()
    })

    test('a queue that could not be read shows why', async () => {
      const api = backend({ getReview: () => Promise.reject(new Error('503')) })
      const panel = within(await open(api))
      expect(await panel.findByRole('alert')).toHaveTextContent(
        "Couldn't load the review queue: 503",
      )
    })
  })
})

describe('preview before apply (F-44)', () => {
  const empty: TimelineState = {
    schema_version: 1,
    masks: {},
    reviewed: {},
    cuts: [],
    mutes: [],
    audio_filters: [],
    rules: [],
  }
  const cut: TimelineState = { ...empty, cuts: [{ start: 2, end: 4 }] }
  const summary = { duration_before: 10, duration_after: 8, removed: [{ start: 2, end: 4 }] }

  /** A backend that proposes a cut and keeps it waiting until accepted or rejected. */
  function proposing(overrides: Partial<ApiClient> = {}) {
    let waiting = false
    let applied = false
    const pending = (problem: string | null = null) => ({
      request_id: 'r_cut',
      text: 'cut 0:02 to 0:04',
      reply: 'Cut 0:02–0:04.',
      steps: [],
      state: cut,
      preview: summary,
      problem,
    })
    const api: ApiClient = {
      ...mock(),
      health: () => Promise.resolve({ status: 'ok', backend: 'stub' }),
      sendRequest: () => {
        waiting = true
        return Promise.resolve({
          request_id: 'r_cut',
          status: 'preview' as const,
          reply: 'Cut 0:02–0:04. Nothing is changed until you apply it.',
          steps: [],
          preview: summary,
        })
      },
      getPreview: () => Promise.resolve(waiting ? pending() : null),
      acceptPreview: () => {
        waiting = false
        applied = true
        return Promise.resolve({
          request_id: 'r_cut',
          status: 'applied' as const,
          reply: 'Cut 0:02–0:04.',
          steps: [],
        })
      },
      rejectPreview: () => {
        waiting = false
        return Promise.resolve({
          request_id: 'r_cut',
          status: 'not_applied' as const,
          reply: 'Discarded the preview. Nothing was changed.',
          steps: [],
        })
      },
      getState: () => Promise.resolve(applied ? cut : empty),
      ...overrides,
    }
    return api
  }

  async function proposeCut() {
    upload()
    await opened()
    fireEvent.change(screen.getByLabelText('Request'), { target: { value: 'cut 0:02 to 0:04' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByRole('group', { name: 'Preview of the proposed edit' })
  }

  test('a proposed cut is previewed, not applied, and the request box waits', async () => {
    render(<App api={proposing()} />)
    await proposeCut()

    expect(screen.getByText(/nothing is applied yet/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Discard' })).toBeEnabled()
    expect(screen.getByLabelText('Request')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
  })

  test('Apply applies it and gives the request box back', async () => {
    render(<App api={proposing()} />)
    await proposeCut()

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))

    await waitFor(() =>
      expect(screen.queryByRole('group', { name: 'Preview of the proposed edit' })).toBeNull(),
    )
    expect(screen.getAllByText('Cut 0:02–0:04.')).toHaveLength(1) // one chat line per request
    expect(screen.getByLabelText('Request')).toBeEnabled()
  })

  test('Discard throws it away and says nothing was changed', async () => {
    render(<App api={proposing()} />)
    await proposeCut()

    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))

    expect(await screen.findByText(/Discarded the preview/)).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Preview of the proposed edit' })).toBeNull()
    expect(screen.getByLabelText('Request')).toBeEnabled()
  })

  test('a failed Apply says so, and the proposal is still there to settle', async () => {
    const api = proposing({ acceptPreview: () => Promise.reject(new Error('disk full')) })
    render(<App api={api} />)
    await proposeCut()

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))

    expect(await screen.findByText(/Applying the preview failed: disk full/)).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Preview of the proposed edit' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Discard' })).toBeEnabled()
  })

  test('a proposal the timeline no longer allows can only be discarded', async () => {
    const api = proposing()
    const stale = {
      request_id: 'r_cut',
      text: 'cut 0:02 to 0:04',
      reply: 'x',
      steps: [],
      state: empty,
      preview: { duration_before: 10, duration_after: 10, removed: [] },
      problem: 'I couldn’t do that: it changed.',
    }
    render(<App api={{ ...api, getPreview: () => Promise.resolve(stale) }} />)
    upload()
    await screen.findByRole('group', { name: 'Preview of the proposed edit' })

    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Discard' })).toBeEnabled()
    expect(screen.getByRole('alert')).toHaveTextContent('it changed')
  })

  test('Export waits while a preview waits: it would leave out the cut the player shows', async () => {
    render(<App api={proposing()} />)
    await proposeCut()

    expect(screen.getByRole('button', { name: /export/i })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    await waitFor(() => expect(screen.getByRole('button', { name: /export/i })).toBeEnabled())
  })

  test('a preview that fails to load still opens the project, and Discard clears it', async () => {
    let broken = true
    const api = proposing({
      getPreview: () =>
        broken ? Promise.reject(new Error('couldn’t read this project’s video')) : Promise.resolve(null),
      rejectPreview: () => {
        broken = false
        return Promise.resolve({
          request_id: 'r_cut',
          status: 'not_applied' as const,
          reply: 'Discarded the preview. Nothing was changed.',
          steps: [],
        })
      },
    })
    render(<App api={api} />)
    upload()

    await screen.findByRole('group', { name: 'Preview of the proposed edit' })
    expect(screen.getByRole('alert')).toHaveTextContent(/Couldn't read the waiting preview/)
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
    expect(screen.getByLabelText('Request')).toBeDisabled() // something may be waiting
    expect(screen.getByRole('button', { name: /export/i })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))

    await waitFor(() =>
      expect(screen.queryByRole('group', { name: 'Preview of the proposed edit' })).toBeNull(),
    )
    expect(screen.getByLabelText('Request')).toBeEnabled()
  })
})

describe('targets by hand (F-14)', () => {
  const masked: TimelineState = {
    schema_version: 1,
    masks: {
      usr_1: [
        {
          start: 0,
          end: null,
          op_id: 'op_1',
          request_id: 'r_1',
          effect: { type: 'blur', padding: 0.15, strength: null },
        },
      ],
    },
    reviewed: {},
    cuts: [],
    mutes: [],
    audio_filters: [],
    rules: [],
  }
  const reply = 'Blurred your box and followed it from 0:00 to 0:03.'

  test('a mask the server wrote is not reported failed when the reads after it fail', async () => {
    let written = false
    const api: ApiClient = {
      ...mock(),
      addTarget: () => {
        written = true
        return Promise.resolve({
          request_id: 'r_1',
          how: 'followed',
          track_id: 'usr_1',
          label: 'object',
          followed: { start: 0, end: 3 },
          lost_before: null,
          lost_after: null,
          reply,
        })
      },
      getState: (id) => (written ? Promise.resolve(masked) : mock().getState(id)),
      // The tracks route fails once the mask is written (a 503, say).
      getTracks: (id) =>
        written ? Promise.reject(new Error('tracks are unavailable')) : mock().getTracks(id),
    }
    render(<App api={api} />)
    upload()
    await opened()

    fireEvent.click(screen.getByRole('button', { name: 'Target' }))
    const surface = screen.getByRole('application')
    surface.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: 200, height: 100, right: 200, bottom: 100 }) as DOMRect
    fireEvent.pointerDown(surface, { button: 0, pointerId: 1, clientX: 20, clientY: 10 })
    fireEvent.pointerMove(surface, { pointerId: 1, clientX: 100, clientY: 60 })
    fireEvent.pointerUp(surface, { pointerId: 1, clientX: 100, clientY: 60 })

    expect(await screen.findByText(reply)).toBeInTheDocument()
    expect(
      screen.getByText(/the player couldn't be refreshed: tracks are unavailable/),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Couldn't mask that/)).not.toBeInTheDocument()
    // The timeline that could be read is shown: the new mask is on it.
    const lanes = within(screen.getByRole('list', { name: 'Timeline lanes' }))
    expect(lanes.getByText('usr_1')).toBeInTheDocument()
  })
})

describe('multi-clip projects (F-62)', () => {
  // This backend can serve the video again, so the open project lands in the address: start
  // each test from the start screen.
  beforeEach(() => window.history.replaceState(null, '', ' '))
  afterEach(() => window.history.replaceState(null, '', ' '))
  const clipOf = (id: string, name: string, start: number, duration: number) => ({
    clip_id: id,
    video: { sha256: id.slice(-1).repeat(64), ext: '.mp4', original_name: name },
    start,
    duration,
    photo: false,
  })
  const noEdits: TimelineState = {
    schema_version: 1,
    masks: {},
    reviewed: {},
    cuts: [],
    mutes: [],
    audio_filters: [],
    rules: [],
  }

  /** A backend that joins clips and moves, adds and removes them in the timeline (phase 2). */
  function joining(overrides: Partial<ApiClient> = {}) {
    const info = {
      storage_version: 2,
      project_id: 'prj_join',
      name: 'beach + 1 more',
      created_at: '2026-12-02T00:00:00Z',
      video: { sha256: 'a'.repeat(64), ext: '.mp4', original_name: 'joined.mp4' },
      clips: [clipOf('clip_a', 'beach.mp4', 0, 4), clipOf('clip_b', 'party.mp4', 4, 6)],
      added_clips: [] as ReturnType<typeof clipOf>[],
    }
    let order = ['clip_a', 'clip_b']
    const timeline = (): TimelineState => {
      const every = [...info.clips, ...info.added_clips]
      let at = 0
      const clips = order.map((id) => {
        const duration = every.find((c) => c.clip_id === id)!.duration
        at += duration
        return { clip_id: id, start: at - duration, end: at }
      })
      return { ...noEdits, clips }
    }
    // The joined video is as long as its clips, as the server's is.
    const detail = async () => ({
      info,
      video: { duration: timeline().clips!.at(-1)!.end, width: 640, height: 360, fps: 30, has_audio: true },
      analysed: true,
    })
    const createProject = vi.fn(async (_files: File[]) => info)
    const reorderClips = vi.fn(async (_id: string, next: string[]) => {
      order = next
      return detail()
    })
    const removeClip = vi.fn(async (_id: string, clipId: string) => {
      order = order.filter((id) => id !== clipId)
      return detail()
    })
    const addClip = vi.fn(async (_id: string, file: File) => {
      info.added_clips.push(clipOf('clip_c', file.name, 0, 2))
      order = [...order, 'clip_c']
      return detail()
    })
    const api: ApiClient = {
      ...mock(),
      createProject,
      reorderClips,
      removeClip,
      addClip,
      getProject: detail,
      getState: async () => timeline(),
      getHistory: async () => ({ requests: [], can_undo: order.includes('clip_c'), can_redo: false }),
      // Undo takes an added clip out again (the only clip change these tests undo).
      undo: async () => {
        order = order.filter((id) => id !== 'clip_c')
        return { requests: [], can_undo: false, can_redo: true }
      },
      getTracks: async () => ({ analysed: true, tracks: [] }),
      videoUrl: (id) => `/api/projects/${id}/video`,
      ...overrides,
    }
    return { api, createProject, reorderClips, removeClip, addClip }
  }

  function pick(...names: string[]) {
    const files = names.map((name) => new File(['fake'], name, { type: 'video/mp4' }))
    fireEvent.change(screen.getByLabelText('Video file'), { target: { files } })
  }

  test('several files are listed in order, can be reordered, and are joined in that order', async () => {
    const { api, createProject } = joining()
    render(<App api={api} />)

    pick('beach.mp4', 'party.mp4')
    pick('sunset.mp4') // added to the list, not uploaded on its own
    const staged = within(screen.getByRole('region', { name: 'Clips to join' }))
    expect(staged.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      expect.stringContaining('beach.mp4'),
      expect.stringContaining('party.mp4'),
      expect.stringContaining('sunset.mp4'),
    ])
    fireEvent.click(staged.getByRole('button', { name: 'Move sunset.mp4 earlier' }))
    fireEvent.click(staged.getByRole('button', { name: 'Remove beach.mp4' }))
    fireEvent.click(staged.getByRole('button', { name: 'Join 2 clips' }))

    await screen.findByText('beach + 1 more', { selector: 'strong' })
    expect(createProject).toHaveBeenCalledTimes(1)
    expect(createProject.mock.calls[0][0].map((f) => f.name)).toEqual(['sunset.mp4', 'party.mp4'])
  })

  test('one file still uploads straight away', async () => {
    const { api, createProject } = joining()
    render(<App api={api} />)
    pick('beach.mp4')
    await waitFor(() => expect(createProject).toHaveBeenCalledTimes(1))
    expect(screen.queryByRole('region', { name: 'Clips to join' })).not.toBeInTheDocument()
  })

  test('the timeline shows the clips, and moving one joins them again', async () => {
    const { api, reorderClips } = joining()
    render(<App api={api} />)
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    await screen.findByText('beach + 1 more', { selector: 'strong' })

    const lane = within(screen.getByRole('list', { name: 'Clips' }))
    expect(lane.getByTitle('1. beach.mp4: 0:00–0:04')).toBeInTheDocument()
    fireEvent.click(lane.getByRole('button', { name: 'Move party.mp4 earlier' }))

    await waitFor(() => expect(reorderClips).toHaveBeenCalledWith('prj_join', ['clip_b', 'clip_a']))
    const moved = within(await screen.findByRole('list', { name: 'Clips' }))
    expect(await moved.findByTitle('1. party.mp4: 0:00–0:06')).toBeInTheDocument()
  })

  test('clips still move after the first edit, and the player loads the new order', async () => {
    const { api, reorderClips } = joining({
      getHistory: async () => ({
        requests: [
          { request_id: 'r_1', source: 'agent', status: 'applied', kinds: ['mute'], text: null, reply: null },
        ],
        can_undo: true,
        can_redo: false,
      }),
    })
    const { container } = render(<App api={api} />)
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    await screen.findByText('beach + 1 more', { selector: 'strong' })
    const before = container.querySelector('video')?.getAttribute('src')

    fireEvent.click(screen.getByRole('button', { name: 'Move beach.mp4 later' }))

    await waitFor(() => expect(reorderClips).toHaveBeenCalledWith('prj_join', ['clip_b', 'clip_a']))
    const lane = within(await screen.findByRole('list', { name: 'Clips' }))
    expect(await lane.findByTitle('2. beach.mp4: 0:06–0:10')).toBeInTheDocument()
    const after = container.querySelector('video')?.getAttribute('src')
    expect(after).toContain('order=')
    expect(after).not.toEqual(before)
  })

  test('a clip can be removed and one added', async () => {
    const { api, removeClip, addClip } = joining()
    render(<App api={api} />)
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    await screen.findByText('beach + 1 more', { selector: 'strong' })

    fireEvent.change(screen.getByLabelText('Add a clip'), {
      target: { files: [new File(['x'], 'sunset.mp4', { type: 'video/mp4' })] },
    })
    await waitFor(() => expect(addClip).toHaveBeenCalledTimes(1))
    let lane = within(await screen.findByRole('list', { name: 'Clips' }))
    expect(await lane.findByTitle('3. sunset.mp4: 0:10–0:12')).toBeInTheDocument()

    fireEvent.click(lane.getByRole('button', { name: 'Remove beach.mp4' }))
    await waitFor(() => expect(removeClip).toHaveBeenCalledWith('prj_join', 'clip_a'))
    lane = within(await screen.findByRole('list', { name: 'Clips' }))
    expect(await lane.findByTitle('1. party.mp4: 0:00–0:06')).toBeInTheDocument()
  })

  test('the header counts the clips there are now, after one is added (dry run 3)', async () => {
    const { api, addClip } = joining()
    render(<App api={api} />)
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    await screen.findByText('beach + 1 more', { selector: 'strong' })

    fireEvent.change(screen.getByLabelText('Add a clip'), {
      target: { files: [new File(['x'], 'sunset.mp4', { type: 'video/mp4' })] },
    })
    await waitFor(() => expect(addClip).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('beach + 2 more', { selector: 'strong' })).toBeInTheDocument()
  })

  test('the header length follows the clips after undoing an added clip (dry run 5)', async () => {
    const { api, addClip } = joining()
    render(<App api={api} />)
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    await screen.findByText('beach + 1 more', { selector: 'strong' })
    expect(screen.getByText('0:10 · 640×360')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Add a clip'), {
      target: { files: [new File(['x'], 'sunset.mp4', { type: 'video/mp4' })] },
    })
    await waitFor(() => expect(addClip).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('0:12 · 640×360')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await screen.findByText('beach + 1 more', { selector: 'strong' })).toBeInTheDocument()
    expect(await screen.findByText('0:10 · 640×360')).toBeInTheDocument()
  })

  test('a name the user gave stays as it is when clips change', async () => {
    const { api } = joining()
    const detail = await api.getProject('prj_join')
    render(
      <App
        api={{
          ...api,
          getProject: async () => ({ ...detail, info: { ...detail.info, name: 'Trip + 9 more' } }),
        }}
      />,
    )
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    expect(await screen.findByText('Trip + 9 more', { selector: 'strong' })).toBeInTheDocument()
  })

  test("a refused reorder says why and keeps the project open", async () => {
    const { api } = joining({
      reorderClips: () => Promise.reject(new ApiError(400, 'this project has boxes drawn by hand')),
    })
    render(<App api={api} />)
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    await screen.findByText('beach + 1 more', { selector: 'strong' })

    fireEvent.click(screen.getByRole('button', { name: 'Move beach.mp4 later' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Couldn't reorder the clips: this project has boxes drawn by hand",
    )
    expect(screen.getByLabelText('Request')).toBeInTheDocument()
  })

  /** `joining()` with a chat that changes the clips the way the server would, and a count of
   * the tracks reads. */
  function chatting(change: {
    send?: (j: ReturnType<typeof joining>) => Promise<unknown>
    accept?: (j: ReturnType<typeof joining>) => Promise<unknown>
    reply: string
  }) {
    const j = joining()
    const getTracks = vi.fn(async () => ({ analysed: true, tracks: [] }))
    let waiting = false
    const api: ApiClient = {
      ...j.api,
      getTracks,
      sendRequest: async () => {
        if (change.send) await change.send(j)
        waiting = Boolean(change.accept)
        return {
          request_id: 'r_clips',
          status: change.accept ? ('preview' as const) : ('applied' as const),
          reply: change.reply,
          steps: [],
        }
      },
      getPreview: async () =>
        waiting
          ? {
              request_id: 'r_clips',
              text: 'remove the first clip',
              reply: change.reply,
              steps: [],
              state: await j.api.getState('prj_join'),
              preview: { duration_before: 10, duration_after: 6, removed: [{ start: 0, end: 4 }] },
            }
          : null,
      acceptPreview: async () => {
        if (change.accept) await change.accept(j)
        waiting = false
        return { request_id: 'r_clips', status: 'applied' as const, reply: change.reply, steps: [] }
      },
    }
    return { api, getTracks }
  }

  async function joinAndSend(text: string) {
    pick('beach.mp4', 'party.mp4')
    fireEvent.click(screen.getByRole('button', { name: 'Join 2 clips' }))
    await screen.findByText('beach + 1 more', { selector: 'strong' })
    await waitFor(() => expect(screen.getByLabelText('Request')).toBeEnabled())
    fireEvent.change(screen.getByLabelText('Request'), { target: { value: text } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  }

  test('a clip moved from chat loads the new order and reads the tracks again (F-62)', async () => {
    const { api, getTracks } = chatting({
      send: (j) => j.reorderClips('prj_join', ['clip_b', 'clip_a']),
      reply: 'Moved clip 2 to the start.',
    })
    const { container } = render(<App api={api} />)
    const reads = () => getTracks.mock.calls.length

    await joinAndSend('move clip 2 to the start')
    const before = { src: container.querySelector('video')?.getAttribute('src'), reads: reads() }

    expect(await screen.findByText('Moved clip 2 to the start.')).toBeInTheDocument()
    const lane = within(await screen.findByRole('list', { name: 'Clips' }))
    expect(await lane.findByTitle('1. party.mp4: 0:00–0:06')).toBeInTheDocument()
    await waitFor(() => expect(reads()).toBe(before.reads + 1))
    const after = container.querySelector('video')?.getAttribute('src')
    expect(after).toContain('order=')
    expect(after).not.toEqual(before.src)
  })

  test('a chat edit that leaves the clips where they are keeps the tracks it has', async () => {
    const { api, getTracks } = chatting({ reply: 'Muted 0:00–0:05.' })
    render(<App api={api} />)

    await joinAndSend('mute the first 5 seconds')
    const reads = getTracks.mock.calls.length

    expect(await screen.findByText('Muted 0:00–0:05.')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Request')).toBeEnabled())
    expect(getTracks.mock.calls.length).toBe(reads)
  })

  test('an applied clip removal from chat reads the tracks again (F-62)', async () => {
    const { api, getTracks } = chatting({
      accept: (j) => j.removeClip('prj_join', 'clip_a'),
      reply: 'Removed clip 1, with every edit on it.',
    })
    render(<App api={api} />)

    await joinAndSend('remove the first clip')
    await screen.findByRole('group', { name: 'Preview of the proposed edit' })
    const reads = getTracks.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))

    const lane = within(await screen.findByRole('list', { name: 'Clips' }))
    expect(await lane.findByTitle('1. party.mp4: 0:00–0:06')).toBeInTheDocument()
    await waitFor(() => expect(getTracks.mock.calls.length).toBe(reads + 1))
  })
})

describe('dry run 3: photos and the address', () => {
  beforeEach(() => window.history.replaceState(null, '', ' '))
  afterEach(() => window.history.replaceState(null, '', ' '))

  test("a photo plays the server's one-frame video right after upload, not the picture", async () => {
    const api: ApiClient = { ...mock(), videoUrl: (id) => `/api/projects/${id}/video` }
    const { container } = render(<App api={api} />)
    fireEvent.change(screen.getByLabelText('Video file'), {
      target: { files: [new File(['png'], 'photo.png', { type: 'image/png' })] },
    })
    await opened('photo')
    expect(container.querySelector('video')?.getAttribute('src')).toMatch(
      /^\/api\/projects\/prj_mock\/video/,
    )
  })

  test('a video still plays from this browser right after upload', async () => {
    const api: ApiClient = { ...mock(), videoUrl: (id) => `/api/projects/${id}/video` }
    const { container } = render(<App api={api} />)
    upload()
    await opened()
    expect(container.querySelector('video')?.getAttribute('src')).toMatch(/^blob:/)
  })

  /** A backend with two projects it can serve again. */
  function two(): ApiClient {
    const info = (id: string, name: string) => ({
      storage_version: 1,
      project_id: id,
      name,
      created_at: '2026-12-04T00:00:00Z',
      video: { sha256: 'b'.repeat(64), ext: '.mp4', original_name: `${name}.mp4` },
    })
    const all: Record<string, ReturnType<typeof info>> = {
      prj_a: info('prj_a', 'alpha'),
      prj_b: info('prj_b', 'bravo'),
    }
    return {
      ...mock(),
      getProject: async (id) => {
        if (!all[id]) throw new ApiError(404, `no project '${id}'`)
        return {
          info: all[id],
          video: { duration: 10, width: 640, height: 360, fps: 30, has_audio: true },
          analysed: true,
        }
      },
      getTracks: async () => ({ analysed: true, tracks: [] }),
      videoUrl: (id) => `/api/projects/${id}/video`,
    }
  }

  const goTo = (hash: string) => {
    window.history.replaceState(null, '', hash)
    window.dispatchEvent(new HashChangeEvent('hashchange'))
  }

  test('changing the address opens the project it names, or goes back to the start screen', async () => {
    render(<App api={two()} />)
    goTo('#/p/prj_a')
    await screen.findByText('alpha', { selector: 'strong' })

    goTo('#/p/prj_b')
    await screen.findByText('bravo', { selector: 'strong' })
    expect(screen.queryByText('alpha', { selector: 'strong' })).toBeNull()

    goTo(' ')
    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('Say the edit.')
  })

  test('an address naming a project that is gone keeps the open one, and the address follows it', async () => {
    render(<App api={two()} />)
    goTo('#/p/prj_b')
    await screen.findByText('bravo', { selector: 'strong' })

    goTo('#/p/prj_gone')
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't open the project")
    expect(screen.getByText('bravo', { selector: 'strong' })).toBeInTheDocument()
    await waitFor(() => expect(window.location.hash).toBe('#/p/prj_b'))
  })
})
