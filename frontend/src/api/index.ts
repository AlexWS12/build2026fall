import { httpClient, type ApiClient } from './client'
import { createMockClient } from './mock'

export type { ApiClient } from './client'

/**
 * Picks the backend once, on first use: the real one if `/api/health` answers, demo data
 * otherwise. So `npm run dev` at the repo root (backend + UI) edits for real, and the UI alone
 * still opens. The status badge always says which one answered.
 */
export function createAutoClient(
  real: ApiClient = httpClient,
  demo: () => ApiClient = createMockClient,
): ApiClient {
  let chosen: Promise<ApiClient> | null = null
  const pick = () => (chosen ??= real.health().then(() => real, demo))
  return {
    health: () => pick().then((c) => c.health()),
    listProjects: () => pick().then((c) => c.listProjects()),
    createProject: (files) => pick().then((c) => c.createProject(files)),
    reorderClips: (id, order) => pick().then((c) => c.reorderClips(id, order)),
    addClip: (id, file, index) => pick().then((c) => c.addClip(id, file, index)),
    removeClip: (id, clipId) => pick().then((c) => c.removeClip(id, clipId)),
    renameProject: (id, name) => pick().then((c) => c.renameProject(id, name)),
    deleteProject: (id) => pick().then((c) => c.deleteProject(id)),
    getProject: (id) => pick().then((c) => c.getProject(id)),
    // Only used to reopen a stored project, which demo data never has.
    videoUrl: (id) => real.videoUrl(id),
    captionsUrl: (id, format, timing) => real.captionsUrl(id, format, timing),
    sendRequest: (id, text, selection) => pick().then((c) => c.sendRequest(id, text, selection)),
    getPreview: (id) => pick().then((c) => c.getPreview(id)),
    acceptPreview: (id) => pick().then((c) => c.acceptPreview(id)),
    rejectPreview: (id) => pick().then((c) => c.rejectPreview(id)),
    getState: (id) => pick().then((c) => c.getState(id)),
    getSpeakers: (id) => pick().then((c) => c.getSpeakers(id)),
    getHistory: (id) => pick().then((c) => c.getHistory(id)),
    getMessages: (id) => pick().then((c) => c.getMessages(id)),
    getTracks: (id) => pick().then((c) => c.getTracks(id)),
    getReview: (id) => pick().then((c) => c.getReview(id)),
    reviewItem: (id, itemId, action) => pick().then((c) => c.reviewItem(id, itemId, action)),
    removeMasks: (id, trackIds) => pick().then((c) => c.removeMasks(id, trackIds)),
    setMaskEffect: (id, trackIds, effect) =>
      pick().then((c) => c.setMaskEffect(id, trackIds, effect)),
    correctBox: (id, correction) => pick().then((c) => c.correctBox(id, correction)),
    addTarget: (id, target) => pick().then((c) => c.addTarget(id, target)),
    undo: (id) => pick().then((c) => c.undo(id)),
    trim: (id, start, end) => pick().then((c) => c.trim(id, start, end)),
    redo: (id) => pick().then((c) => c.redo(id)),
    analyse: (id) => pick().then((c) => c.analyse(id)),
    getShapes: (id) => pick().then((c) => c.getShapes(id)),
    makeShapes: (id) => pick().then((c) => c.makeShapes(id)),
    exportVideo: (id, burnCaptions) => pick().then((c) => c.exportVideo(id, burnCaptions)),
    transcribe: (id) => pick().then((c) => c.transcribe(id)),
    getSettings: () => pick().then((c) => c.getSettings()),
    saveSettings: (update) => pick().then((c) => c.saveSettings(update)),
    getCloud: (id) => pick().then((c) => c.getCloud(id)),
    setCloud: (id, allowed) => pick().then((c) => c.setCloud(id, allowed)),
  }
}

const mode: unknown = import.meta.env.VITE_API_MODE

/** `VITE_API_MODE`: `http` = backend only, `mock` = demo data only, unset = pick automatically. */
export const defaultClient: ApiClient =
  mode === 'http' ? httpClient : mode === 'mock' ? createMockClient() : createAutoClient()
