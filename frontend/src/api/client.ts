import type {
  CloudReply,
  AnalysisReply,
  ChatRecord,
  ChatReply,
  CorrectBoxReply,
  CorrectBoxRequest,
  Effect,
  Diarization,
  ExportReply,
  Health,
  HistoryReply,
  ProjectDetail,
  PreviewReply,
  ProjectInfo,
  ReviewAction,
  ReviewReply,
  TargetReply,
  TargetRequest,
  TimelineState,
  TracksReply,
  SettingsReply,
  SettingsUpdate,
  Transcript,
  Selection,
  ShapesReply,
} from './types'

/**
 * Everything the UI asks of the backend. `httpClient` talks to the real routes; the mock
 * (mock.ts) answers with demo data so the UI works with no backend running.
 */
export interface ApiClient {
  health(): Promise<Health>
  /** Projects on this server, newest first. */
  listProjects(): Promise<ProjectInfo[]>
  /**
   * Upload a video and create a project on it. Several files, in order, make a multi-clip
   * project (F-62): the server joins them into one video and lists them in `info.clips`.
   */
  createProject(files: File[]): Promise<ProjectInfo>
  /** Put a multi-clip project's clips in a new order (F-62); edits move with their clips. */
  reorderClips(projectId: string, order: string[]): Promise<ProjectDetail>
  /** Add a clip to a multi-clip project at `index` (default: last). Undo takes it out. */
  addClip(projectId: string, file: File, index?: number): Promise<ProjectDetail>
  /** Take a clip out of a multi-clip project, with its edits. Undo brings it back. */
  removeClip(projectId: string, clipId: string): Promise<ProjectDetail>
  /** Give a project a new name. */
  renameProject(projectId: string, name: string): Promise<ProjectInfo>
  /** Delete a project: its timeline, chat and exports. There is no undo. */
  deleteProject(projectId: string): Promise<void>
  getProject(projectId: string): Promise<ProjectDetail>
  /** Where the project's source video plays from. */
  videoUrl(projectId: string): string
  /**
   * The project's subtitles as a file (F-61). `output` timing fits an export of the current
   * timeline (the default); `source` fits the original video, which is what the player plays.
   */
  captionsUrl(projectId: string, format: 'srt' | 'vtt', timing?: 'output' | 'source'): string
  /**
   * Send a chat request; the agent plans it and the server applies it to the timeline.
   * `selection` is what the user pointed at with it (F-66), so "blur this" knows what "this" is.
   */
  sendRequest(projectId: string, text: string, selection?: Selection): Promise<ChatReply>
  /** The cut or keep waiting for a go-ahead, or null when none waits (F-44). */
  getPreview(projectId: string): Promise<PreviewReply | null>
  /** Apply the waiting edit. */
  acceptPreview(projectId: string): Promise<ChatReply>
  /** Discard the waiting edit; nothing is written. */
  rejectPreview(projectId: string): Promise<ChatReply>
  getState(projectId: string): Promise<TimelineState>
  getHistory(projectId: string): Promise<HistoryReply>
  getMessages(projectId: string): Promise<ChatRecord[]>
  getTracks(projectId: string): Promise<TracksReply>
  /** The stretches of the masks worth a look, most serious first. */
  getReview(projectId: string): Promise<ReviewReply>
  /** Confirm a stretch of the review queue as it is, or cut it out; the queue comes back. */
  reviewItem(
    projectId: string,
    itemId: string,
    action: ReviewAction['action'],
  ): Promise<ReviewReply>
  /** Stop masking these tracks over the whole clip, as a hand edit (F-42). Undo brings them back. */
  removeMasks(projectId: string, trackIds: string[]): Promise<HistoryReply>
  /** Change the effect of these tracks' masks over the whole clip, as a hand edit (F-42). */
  setMaskEffect(projectId: string, trackIds: string[], effect: Effect['type']): Promise<HistoryReply>
  /** Move a masked target's box to where it really is on the frame at `t` (F-42). */
  correctBox(projectId: string, correction: CorrectBoxRequest): Promise<CorrectBoxReply>
  /** Mask the target clicked or boxed on the frame at `t` (F-14); undo takes it back. */
  addTarget(projectId: string, target: TargetRequest): Promise<TargetReply>
  /** Undo the latest request still in effect. */
  undo(projectId: string): Promise<HistoryReply>
  /** Keep only `start`..`end` of the source (the timeline's trim handles), as a hand edit. */
  trim(projectId: string, start: number, end: number): Promise<HistoryReply>
  redo(projectId: string): Promise<HistoryReply>
  /** Find and track people, faces and plates in the video (slow the first time). */
  analyse(projectId: string): Promise<AnalysisReply>
  /** The masked targets' shapes already made (F-15), for the preview. */
  getShapes(projectId: string): Promise<ShapesReply>
  /** Make the missing shapes first (slow the first time; 503 if the server can't). */
  makeShapes(projectId: string): Promise<ShapesReply>
  /**
   * Render the timeline to a new file. `burnCaptions` draws the captions (F-61) into the picture;
   * the server refuses it (422) when the video has no transcript.
   */
  exportVideo(projectId: string, burnCaptions?: boolean): Promise<ExportReply>
  /** The video's transcript, made on the server if it isn't cached yet (slow the first time). */
  transcribe(projectId: string): Promise<Transcript>
  /**
   * Who spoke when (F-32): the video's cached speaker turns, or null when it has none. The
   * player silences a muted speaker's turns with them, and the transcript names each line's
   * speaker.
   */
  getSpeakers(projectId: string): Promise<Diarization | null>
  /** Which models plan and judge, the Ollama server, and whether each cloud key is set. */
  getSettings(): Promise<SettingsReply>
  /** Save settings; the server checks them first and refuses (422) any that can't work. */
  saveSettings(update: SettingsUpdate): Promise<SettingsReply>
  /** Whether this project allows cloud models (D-017: off by default). */
  getCloud(projectId: string): Promise<CloudReply>
  /** Allow or stop cloud models in this project. */
  setCloud(projectId: string, allowed: boolean): Promise<CloudReply>
}

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/** The server's own words for an error, when it sent some (FastAPI's `detail`). */
async function errorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const body: unknown = await response.json()
    const detail = (body as { detail?: unknown } | null)?.detail
    if (typeof detail === 'string' && detail) return detail
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => (item as { msg?: unknown } | null)?.msg)
        .filter((msg): msg is string => typeof msg === 'string')
      if (messages.length) return messages.join('; ')
    }
  } catch {
    // Not JSON (a proxy error page, an empty body): fall through to the status line.
  }
  return fallback
}

/** What the chat says when the backend can't be reached (it's stopped, or the proxy has nothing). */
export const SERVER_DOWN = "the editor's server isn't answering"

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, init)
  } catch {
    throw new ApiError(0, SERVER_DOWN)
  }
  if (!response.ok) {
    // The dev proxy answers 502/503/504 with no JSON when the backend is down.
    const gateway = response.status === 502 || response.status === 503 || response.status === 504
    const fallback = gateway ? SERVER_DOWN : `${init?.method ?? 'GET'} ${path} failed: ${response.status}`
    throw new ApiError(response.status, await errorMessage(response, fallback))
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

const project = (projectId: string, rest = '') =>
  `/api/projects/${encodeURIComponent(projectId)}${rest}`
const post = <T>(path: string) => call<T>(path, { method: 'POST' })
const put = <T>(path: string, body: unknown) =>
  call<T>(path, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

export const httpClient: ApiClient = {
  health: () => call('/api/health'),
  listProjects: () => call('/api/projects'),
  createProject: (files) => {
    const body = new FormData()
    for (const file of files) body.append('file', file)
    return call('/api/projects', { method: 'POST', body })
  },
  renameProject: (projectId, name) =>
    call(project(projectId), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    }),
  deleteProject: (projectId) => call<void>(project(projectId), { method: 'DELETE' }),
  reorderClips: (projectId, order) =>
    call(project(projectId, '/clips'), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ order }),
    }),
  addClip: (projectId, file, index) => {
    const body = new FormData()
    body.append('file', file)
    if (index !== undefined) body.append('index', String(index))
    return call(project(projectId, '/clips'), { method: 'POST', body })
  },
  removeClip: (projectId, clipId) =>
    call(project(projectId, `/clips/${encodeURIComponent(clipId)}`), { method: 'DELETE' }),
  getProject: (projectId) => call(project(projectId)),
  videoUrl: (projectId) => project(projectId, '/video'),
  captionsUrl: (projectId, format, timing = 'output') =>
    project(projectId, `/captions?format=${format}&timing=${timing}`),
  sendRequest: (projectId, text, selection) =>
    call(project(projectId, '/requests'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(selection ? { text, selection } : { text }),
    }),
  // A 200 with null when nothing waits (bug F: a 404 here filled the console after every
  // request). A 404 now means the project itself is gone, which is an error like any other.
  getPreview: (projectId) => call<PreviewReply | null>(project(projectId, '/preview')),
  acceptPreview: (projectId) => post(project(projectId, '/preview/accept')),
  rejectPreview: (projectId) => post(project(projectId, '/preview/reject')),
  getState: (projectId) => call(project(projectId, '/state')),
  getHistory: (projectId) => call(project(projectId, '/history')),
  getMessages: (projectId) => call(project(projectId, '/messages')),
  getTracks: (projectId) => call(project(projectId, '/tracks')),
  getReview: (projectId) => call(project(projectId, '/review')),
  reviewItem: (projectId, itemId, action) =>
    call(project(projectId, `/review/${encodeURIComponent(itemId)}`), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    }),
  removeMasks: (projectId, trackIds) =>
    call(project(projectId, '/masks/remove'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targets: trackIds }),
    }),
  setMaskEffect: (projectId, trackIds, effect) =>
    call(project(projectId, '/masks/effect'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ targets: trackIds, effect }),
    }),
  correctBox: (projectId, correction) =>
    call(project(projectId, '/masks/correct'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(correction),
    }),
  addTarget: (projectId, target) =>
    call(project(projectId, '/targets'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(target),
    }),
  undo: (projectId) => post(project(projectId, '/undo')),
  trim: (projectId, start, end) =>
    call(project(projectId, '/trim'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ start, end }),
    }),
  redo: (projectId) => post(project(projectId, '/redo')),
  analyse: (projectId) => post(project(projectId, '/analysis')),
  getShapes: (projectId) => call(project(projectId, '/shapes')),
  makeShapes: (projectId) => post(project(projectId, '/shapes')),
  exportVideo: (projectId, burnCaptions = false) =>
    post(project(projectId, burnCaptions ? '/exports?captions=burn' : '/exports')),
  transcribe: (projectId) => post(project(projectId, '/transcript')),
  // A 404 is "never diarized": not an error, the player then plays speaker mutes unmuted
  // (only the export, which refuses without turns, can be wrong about them).
  getSpeakers: (projectId) =>
    call<Diarization>(project(projectId, '/speakers')).catch((error: unknown) => {
      if (error instanceof ApiError && error.status === 404) return null
      throw error
    }),
  getSettings: () => call('/api/settings'),
  saveSettings: (update) => put('/api/settings', update),
  getCloud: (projectId) => call(project(projectId, '/cloud')),
  setCloud: (projectId, allowed) => put(project(projectId, '/cloud'), { allowed }),
}
