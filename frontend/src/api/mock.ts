import editSession from '../../../backend/src/vibe/contract/examples/edit_session.state.json'
import { ApiError, type ApiClient } from './client'
import type { HistoryReply, ProjectInfo, SettingsReply, TimelineState } from './types'

// The contract's own example, so the timeline view always draws a state the backend can fold.
const exampleState = editSession as TimelineState

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/** The example's requests, as the history route would list them. */
function exampleHistory(): HistoryReply {
  const ids = new Set<string>()
  for (const span of [
    ...Object.values(exampleState.masks).flat(),
    ...exampleState.mutes,
    ...exampleState.audio_filters,
  ]) {
    ids.add(span.request_id)
  }
  return {
    requests: [...ids].sort().map((request_id) => ({
      request_id,
      source: 'agent',
      status: 'applied',
      kinds: [],
      text: null,
      reply: null,
    })),
    // Demo data is read-only: there is no op log behind it to undo.
    can_undo: false,
    can_redo: false,
  }
}

/**
 * A fake backend with demo data: any upload becomes a project whose timeline is the contract
 * example. It never claims an edit happened, so every request replies `not_applied`.
 */
export function createMockClient({ delayMs = 300 }: { delayMs?: number } = {}): ApiClient {
  let requests = 0
  let current: ProjectInfo | null = null

  const unavailable = (what: string) =>
    new ApiError(503, `${what} needs the real backend; this is demo data.`)

  return {
    async health() {
      await wait(delayMs)
      // Not "ok": the badge should never suggest a real backend answered.
      return { status: 'mock', backend: 'stub' }
    },
    async listProjects() {
      await wait(delayMs)
      return []
    },
    async createProject(files) {
      await wait(delayMs)
      if (files.length !== 1) throw unavailable('Joining several clips')
      const [file] = files
      const dot = file.name.lastIndexOf('.')
      current = {
        storage_version: 1,
        project_id: 'prj_mock',
        name: dot > 0 ? file.name.slice(0, dot) : file.name,
        created_at: new Date().toISOString(),
        video: {
          sha256: '0'.repeat(64),
          ext: dot > 0 ? file.name.slice(dot).toLowerCase() : '',
          original_name: file.name,
        },
      }
      return current
    },
    async renameProject(projectId, name) {
      await wait(delayMs)
      if (!current || current.project_id !== projectId) throw new ApiError(404, `no project '${projectId}'`)
      current = { ...current, name: name.trim() }
      return current
    },
    async deleteProject(projectId) {
      await wait(delayMs)
      if (!current || current.project_id !== projectId) throw new ApiError(404, `no project '${projectId}'`)
      current = null
    },
    async reorderClips() {
      await wait(delayMs)
      throw unavailable('Reordering clips')
    },
    async addClip() {
      await wait(delayMs)
      throw unavailable('Adding clips')
    },
    async removeClip() {
      await wait(delayMs)
      throw unavailable('Removing clips')
    },
    async getProject(projectId) {
      await wait(delayMs)
      if (!current || current.project_id !== projectId) {
        throw new ApiError(404, `no project '${projectId}'`)
      }
      return {
        info: current,
        // Unknown until the player has loaded the file: the UI falls back to its own reading.
        video: { duration: 0, width: 16, height: 9, fps: 0, has_audio: true },
        analysed: false,
      }
    },
    videoUrl: () => '',
    captionsUrl: () => '',
    async sendRequest(_projectId, text, selection) {
      await wait(delayMs)
      requests += 1
      const pointed = selection ? ' (with something pointed at)' : ''
      return {
        request_id: `r_mock_${requests}`,
        status: 'not_applied',
        reply: `(mock) Got "${text}"${pointed}. The agent (F-05) will turn requests like this into edits.`,
        steps: [],
      }
    },
    async getPreview() {
      await wait(delayMs)
      return null // the mock never proposes an edit
    },
    async acceptPreview() {
      await wait(delayMs)
      throw new ApiError(404, 'no preview is waiting')
    },
    async rejectPreview() {
      await wait(delayMs)
      throw new ApiError(404, 'no preview is waiting')
    },
    async getState() {
      await wait(delayMs)
      return exampleState
    },
    async getHistory() {
      await wait(delayMs)
      return exampleHistory()
    },
    async getMessages() {
      await wait(delayMs)
      return []
    },
    async getTracks() {
      await wait(delayMs)
      return { analysed: false, outdated: false, tracks: [] }
    },
    async getReview() {
      await wait(delayMs)
      return { analysed: false, items: [], held_seconds: 0, rules_not_audited: [] }
    },
    async reviewItem() {
      await wait(delayMs)
      throw unavailable('Reviewing')
    },
    async removeMasks() {
      await wait(delayMs)
      throw unavailable('Removing a mask')
    },
    async trim() {
      await wait(delayMs)
      throw unavailable('Trimming')
    },
    async setMaskEffect() {
      await wait(delayMs)
      throw unavailable('Changing a mask')
    },
    async correctBox() {
      await wait(delayMs)
      throw unavailable('Correcting a box')
    },
    async addTarget() {
      await wait(delayMs)
      throw unavailable('Targeting by hand')
    },
    async undo() {
      await wait(delayMs)
      throw unavailable('Undo')
    },
    async redo() {
      await wait(delayMs)
      throw unavailable('Redo')
    },
    async analyse() {
      await wait(delayMs)
      throw unavailable('Analysis')
    },
    async getShapes() {
      await wait(delayMs)
      return { shapes: {} }
    },
    async makeShapes() {
      await wait(delayMs)
      throw unavailable('Shapes')
    },
    async exportVideo() {
      await wait(delayMs)
      throw unavailable('Export')
    },
    async getSpeakers() {
      await wait(delayMs)
      return null // the demo video was never diarized
    },
    async transcribe() {
      await wait(delayMs)
      const word = (text: string, start: number, end: number) => ({
        text,
        start,
        end,
        probability: 0.9,
      })
      return {
        model: 'mock',
        language: 'en',
        segments: [
          {
            start: 1.2,
            end: 2.0,
            text: '(mock) Hello there.',
            words: [word('Hello', 1.2, 1.6), word('there.', 1.6, 2.0)],
          },
        ],
      }
    },
    async getSettings() {
      await wait(delayMs)
      return mockSettings()
    },
    async saveSettings() {
      await wait(delayMs)
      throw unavailable('Saving settings')
    },
    async getCloud() {
      await wait(delayMs)
      return { allowed: false, allowed_at: null }
    },
    async setCloud() {
      await wait(delayMs)
      throw unavailable('Allowing cloud models')
    },
  }
}

/** What the Settings page shows with no backend: templates only, no keys, nothing to save. */
function mockSettings(): SettingsReply {
  const unset = { value: null, source: null }
  const noKey = { set: false, hint: null, source: null }
  return {
    planner: unset,
    planner_options: [
      { id: 'gemma4-e4b', label: 'Gemma 4 E4B (local)', provider: 'local', cloud: false },
      { id: 'opus-5-5', label: 'Claude Opus 5.5', provider: 'anthropic', cloud: true },
      { id: 'gpt-5.6-terra', label: 'GPT-5.6 Terra', provider: 'openai', cloud: true },
      { id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite', provider: 'gemini', cloud: true },
    ],
    judge: unset,
    judge_options: [
      { id: 'claude-haiku-5-5', label: 'Claude Haiku 5.5', provider: 'anthropic', cloud: true },
      { id: 'gpt-5.6-terra', label: 'GPT-5.6 Terra', provider: 'openai', cloud: true },
    ],
    ollama_url: { value: 'http://localhost:11434', source: null },
    local_models_error: 'demo data: no Ollama server',
    keys: { anthropic: noKey, openai: noKey, gemini: noKey },
    model_backend: 'stub',
    vision: { values: VISION_DEFAULTS, defaults: VISION_DEFAULTS, detectors_from_env: false },
  }
}

const VISION_DEFAULTS = { face_threshold: 0.6, face_grow: 2.2, min_conf: 0.3, uncertain_below: 0.5 }
