import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../api'
import { ApiError } from '../api/client'
import type {
  CorrectBoxRequest,
  Effect,
  HistoryReply,
  PreviewReply,
  ProjectInfo,
  ReviewReply,
  Selection,
  ShapesReply,
  TargetRequest,
  TimelineState,
  Track,
} from '../api/types'
import {
  initialSession,
  transition,
  type PendingData,
  type ReviewData,
  type Session,
  type SessionEvent,
  type Snapshot,
  type Sync,
} from './session'
import { loadSaved, storeSaved, toSaved } from './saved'

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error))

const HASH_PREFIX = '#/p/'

/** A photo the server turns into a one-frame video (F-60): by its type, or its name when the
 * browser gives no type. */
const isPhoto = (file: File) =>
  file.type.startsWith('image/') || /\.(jpe?g|png|webp)$/i.test(file.name)

/** The project id in an address's hash (`#/p/<id>`), or null when it names none. */
function projectInHash(hash: string): string | null {
  if (!hash.startsWith(HASH_PREFIX)) return null
  try {
    return decodeURIComponent(hash.slice(HASH_PREFIX.length)) || null
  } catch {
    return null // a malformed escape: not a project anyone can open
  }
}

/** A multi-clip project's clip order (F-62), to tell whether a request moved its clips. */
const clipOrder = (timeline: TimelineState | null) =>
  (timeline?.clips ?? []).map((clip) => clip.clip_id).join(',')

/** After an edit the server only allows while nothing waits (it answers 409 otherwise). */
const NOTHING_WAITING: PendingData = { pending: null, pendingError: null }

export interface SessionCommands {
  /** One file: a project on it. Several, in order: a multi-clip project, joined (F-62). */
  upload(files: File[]): Promise<void>
  /** Put a multi-clip project's clips in this order (clip ids). Edits move with their clips. */
  reorderClips(order: string[]): Promise<void>
  /** Add a clip at `index` (default: last) to a multi-clip project. */
  addClip(file: File, index?: number): Promise<void>
  /** Take a clip out of a multi-clip project, with its edits. */
  removeClip(clipId: string): Promise<void>
  open(projectId: string): Promise<void>
  /** Send a chat message, with what the user pointed at for it if anything (F-66). */
  send(text: string): Promise<void>
  /** Point at something for the next chat message (F-66), or take it back with `null`. */
  select(selection: Selection | null): void
  undo(): Promise<void>
  redo(): Promise<void>
  analyse(): Promise<void>
  /** Read again whether the analysis matches Settings' vision thresholds (after a save). */
  checkAnalysis(): Promise<void>
  /** Render the timeline; `burnCaptions` draws the captions into the picture (F-61). */
  exportVideo(burnCaptions?: boolean): Promise<void>
  transcribe(): Promise<void>
  /** Apply the cut or keep that is waiting for a go-ahead. */
  accept(): Promise<void>
  /** Discard it; nothing is changed. */
  reject(): Promise<void>
  /** Confirm a stretch of the review queue as it is, or cut it out. */
  review(itemId: string, action: 'confirm' | 'cut'): Promise<void>
  /** Stop masking these tracks over the whole clip (a hand edit: clicked in the player). */
  removeMasks(trackIds: string[], label: string): Promise<void>
  /** Change the effect of these tracks' masks over the whole clip (F-42, a hand edit). */
  setMaskEffect(trackIds: string[], effect: Effect['type'], label: string): Promise<void>
  /** Move a masked track's box to where it really is on the frame at `t` (F-42, a hand edit). */
  correctBox(correction: CorrectBoxRequest, label: string): Promise<void>
  /** Keep only `start`..`end` of the source (the timeline's trim handles). */
  trim(start: number, end: number): Promise<void>
  /** Mask the target clicked or boxed in the player (F-14). */
  target(target: TargetRequest): Promise<void>
  /** Leave the open project and go back to the start screen. */
  close(): void
}

/**
 * Runs the session machine (session.ts) against an ApiClient. Each command sends a `*_started`
 * event first and stops if the machine refuses it, so a double click or a request made while
 * the project is busy never reaches the server.
 */
export function useSession(api: ApiClient): { session: Session; commands: SessionCommands } {
  const [session, setSession] = useState<Session>(initialSession)
  const current = useRef(session)

  const dispatch = useCallback((event: SessionEvent): boolean => {
    const next = transition(current.current, event)
    if (next === current.current) return false
    current.current = next
    setSession(next)
    return true
  }, [])

  const commands = useMemo<SessionCommands>(() => {
    const projectId = () =>
      current.current.status === 'open' ? current.current.project.detail.info.project_id : null

    /** The review queue; when it can't be read the reason is kept, and nothing else fails. */
    const reviewOf = (id: string): Promise<ReviewData> =>
      api.getReview(id).then(
        (review) => ({ review, reviewError: null }),
        (error: unknown) => ({ review: null, reviewError: errorText(error) }),
      )

    /** The edit waiting for a go-ahead. When it can't be read the project still opens, but
     * not as if nothing waits: the reason is kept, requests wait, and Discard stays offered. */
    const pendingOf = (id: string): Promise<PendingData> =>
      api.getPreview(id).then(
        (pending: PreviewReply | null) => ({ pending, pendingError: null }),
        (error: unknown) => ({ pending: null, pendingError: errorText(error) }),
      )

    const sync = async (id: string): Promise<Sync> => {
      const [timeline, history, review, pending] = await Promise.all([
        api.getState(id),
        api.getHistory(id),
        reviewOf(id),
        pendingOf(id),
      ])
      return { timeline, history, ...review, ...pending }
    }

    const snapshot = async (id: string, videoUrl: () => string): Promise<Snapshot> => {
      const [detail, timeline, history, messages, tracks, review, pending, speakers] =
        await Promise.all([
          api.getProject(id),
          api.getState(id),
          api.getHistory(id),
          api.getMessages(id),
          api.getTracks(id),
          reviewOf(id),
          pendingOf(id),
          // Only for the preview and the transcript's labels: an error opens the project anyway.
          api.getSpeakers(id).catch(() => null),
        ])
      return {
        detail,
        timeline,
        history,
        messages,
        tracks: tracks.tracks,
        analysed: tracks.analysed,
        outdated: tracks.outdated === true,
        ...review,
        ...pending,
        speakers,
        videoUrl: videoUrl(),
      }
    }

    /** A joined video's address, named by its content, so a reorder never plays the old one
     * from the browser's cache. */
    const joinedUrl = (info: ProjectInfo) => {
      const url = api.videoUrl(info.project_id)
      return url && `${url}?v=${info.video.sha256.slice(0, 12)}`
    }

    /**
     * Change a multi-clip project's clips (F-62 phase 2), then load it again: the video, the
     * timeline and the tracks all moved. The player's address follows the clip order (App), so
     * the new order is never played from the browser's cache. Each clip is analysed on its own,
     * so only a clip that's new needs analysing; the server answers from its cache for the rest.
     */
    const changeClips = async (label: string, failed: string, change: (id: string) => Promise<unknown>) => {
      const id = projectId()
      if (id === null) return
      if (!dispatch({ type: 'open_started', label })) return
      let loaded: Snapshot
      try {
        await change(id)
        loaded = await snapshot(id, () => api.videoUrl(id))
      } catch (error) {
        dispatch({ type: 'open_failed', message: `${failed}: ${errorText(error)}` })
        // The project is still there as it was: open it again rather than leave nothing open.
        const again = await snapshot(id, () => api.videoUrl(id)).catch(() => null)
        if (again && dispatch({ type: 'open_started', label: 'Opening the project…' })) {
          dispatch({ type: 'open_succeeded', snapshot: again })
        }
        return
      }
      dispatch({ type: 'open_succeeded', snapshot: loaded })
      if (!loaded.analysed) await analyse(true)
    }

    /** The open project's timeline as it is now, before a request changes it. */
    const timelineNow = () =>
      current.current.status === 'open' ? current.current.project.timeline : null

    /**
     * The tracks again when a chat request (or its accepted preview) moved, removed or brought
     * back clips (F-62): each clip's tracks move with it, so the old ones would be drawn on the
     * wrong footage. Undefined when the clip order didn't change: the tracks stay as they are.
     */
    const tracksIfClipsMoved = async (
      id: string,
      before: TimelineState | null,
      after: TimelineState,
    ): Promise<Track[] | undefined> =>
      clipOrder(before) === clipOrder(after) ? undefined : (await api.getTracks(id)).tracks

    /** Undo or redo: the timeline and history, and the tracks when the clips may have moved. */
    const afterHistory = async (id: string, history: HistoryReply): Promise<SessionEvent> => {
      const [timeline, review] = await Promise.all([api.getState(id), reviewOf(id)])
      const tracks = timeline.clips?.length ? (await api.getTracks(id)).tracks : undefined
      return {
        type: 'history_settled',
        sync: { history, timeline, ...review, ...NOTHING_WAITING },
        tracks,
      }
    }

    /** One activity on the open project: started, then settled or failed (with a resync). */
    const run = async (started: SessionEvent, work: (id: string) => Promise<SessionEvent>) => {
      const id = projectId()
      if (id === null || !dispatch(started)) return
      try {
        dispatch(await work(id))
      } catch (error) {
        const resynced = await sync(id).catch(() => undefined)
        dispatch({ type: 'activity_failed', message: errorText(error), sync: resynced })
      }
    }

    /**
     * Make sure the video is analysed (F-10). `afterUpload`: started by the UI itself, so a
     * server that can't analyse (503) settles quietly instead of failing; anything else fails.
     */
    const analyse = (afterUpload: boolean) =>
      run({ type: 'analysis_started' }, async (id) => {
        let quiet = false
        try {
          await api.analyse(id)
        } catch (error) {
          if (!(afterUpload && error instanceof ApiError && error.status === 503)) throw error
          quiet = true
        }
        const [{ analysed, outdated, tracks }, review] = await Promise.all([
          api.getTracks(id),
          reviewOf(id),
        ])
        return { type: 'analysis_settled', analysed, outdated, tracks, quiet, ...review }
      })

    return {
      async upload(files) {
        if (files.length === 0) return
        const label = files.length === 1 ? files[0].name : `${files.length} clips`
        if (!dispatch({ type: 'open_started', label: `Uploading ${label}…` })) return
        let loaded: Snapshot
        try {
          const created = await api.createProject(files)
          // One video: the player plays it locally, no need to download what was just uploaded.
          // Several were joined on the server, and a photo became a one-frame video there
          // (F-60), so the player plays the server's video: a browser can't play a PNG as a
          // video (dry run 3, bug 3).
          loaded = await snapshot(created.project_id, () =>
            files.length === 1 && !isPhoto(files[0])
              ? URL.createObjectURL(files[0])
              : joinedUrl(created) || URL.createObjectURL(files[0]),
          )
        } catch (error) {
          dispatch({ type: 'open_failed', message: `Upload failed: ${errorText(error)}` })
          return
        }
        dispatch({ type: 'open_succeeded', snapshot: loaded })
        // A new video gets analysed right away, so "blur the person in red" has people to look at.
        if (!loaded.analysed) await analyse(true)
      },
      reorderClips: (order) =>
        changeClips('Joining the clips in the new order…', "Couldn't reorder the clips", (id) =>
          api.reorderClips(id, order),
        ),
      addClip: (file, index) =>
        changeClips(`Adding ${file.name}…`, "Couldn't add the clip", (id) =>
          api.addClip(id, file, index),
        ),
      removeClip: (clipId) =>
        changeClips('Taking the clip out…', "Couldn't remove the clip", (id) =>
          api.removeClip(id, clipId),
        ),
      async open(id) {
        if (!dispatch({ type: 'open_started', label: 'Opening the project…' })) return
        const saved = loadSaved(id)
        try {
          const loaded = await snapshot(id, () => api.videoUrl(id))
          dispatch({ type: 'open_succeeded', snapshot: { ...loaded, saved } })
        } catch (error) {
          dispatch({ type: 'open_failed', message: `Couldn't open the project: ${errorText(error)}` })
          return
        }
        // The transcript was made in an earlier visit, so the server has it cached: show it
        // again. If that fails, say nothing; the Transcribe button is still there.
        if (saved?.transcribed) {
          if (!dispatch({ type: 'transcript_started' })) return
          try {
            dispatch({ type: 'transcript_settled', transcript: await api.transcribe(id) })
          } catch (error) {
            dispatch({ type: 'activity_failed', message: errorText(error), quiet: true })
          }
        }
      },
      send: (text) => {
        const now = current.current
        const selection = now.status === 'open' ? now.project.selection : null
        return run({ type: 'request_started', text }, async (id) => {
          if (!selection) {
            const before = timelineNow()
            const reply = await api.sendRequest(id, text)
            const synced = await sync(id)
            // "move clip 3 to the start" (F-62): the player's address follows the new order
            // (App), and the tracks are read again so the masks stay on their clips.
            const tracks = await tracksIfClipsMoved(id, before, synced.timeline)
            return { type: 'request_settled', reply, sync: synced, tracks }
          }
          const reply = await api.sendRequest(id, text, selection)
          // A box followed for this request is a new hand-drawn track: the player needs it to
          // draw the mask.
          const [synced, read] = await Promise.all([sync(id), api.getTracks(id)])
          return { type: 'request_settled', reply, sync: synced, tracks: read.tracks }
        })
      },
      select(selection) {
        dispatch({ type: 'selection_set', selection })
      },
      undo: () => run({ type: 'undo_started' }, async (id) => afterHistory(id, await api.undo(id))),
      redo: () => run({ type: 'redo_started' }, async (id) => afterHistory(id, await api.redo(id))),
      removeMasks: (trackIds, label) =>
        run({ type: 'remove_started', label }, async (id) => {
          const history = await api.removeMasks(id, trackIds)
          const [timeline, review] = await Promise.all([api.getState(id), reviewOf(id)])
          return { type: 'remove_settled', sync: { history, timeline, ...review, ...NOTHING_WAITING } }
        }),
      setMaskEffect: (trackIds, effect, label) =>
        run({ type: 'restyle_started', label, effect }, async (id) => {
          const history = await api.setMaskEffect(id, trackIds, effect)
          const [timeline, review] = await Promise.all([api.getState(id), reviewOf(id)])
          return {
            type: 'restyle_settled',
            sync: { history, timeline, ...review, ...NOTHING_WAITING },
          }
        }),
      correctBox: (correction, label) =>
        run({ type: 'correct_started', label }, async (id) => {
          const reply = await api.correctBox(id, correction)
          // The masks moved once the server replied: a read that fails after this must not say
          // the correction failed. The corrected box is a new hand-drawn track the player needs.
          const [synced, read] = await Promise.allSettled([sync(id), api.getTracks(id)])
          const failed = [synced, read].find(
            (r): r is PromiseRejectedResult => r.status === 'rejected',
          )
          return {
            type: 'correct_settled',
            reply,
            sync: synced.status === 'fulfilled' ? synced.value : null,
            tracks: read.status === 'fulfilled' ? read.value.tracks : null,
            refreshError: failed ? errorText(failed.reason) : null,
          }
        }),
      analyse: () => analyse(false),
      async checkAnalysis() {
        const id = projectId()
        if (!id) return
        try {
          const { outdated } = await api.getTracks(id)
          // Another project may have opened meanwhile: this answer is about the old one.
          if (projectId() === id) dispatch({ type: 'analysis_checked', outdated: outdated === true })
        } catch {
          // Only a hint for the header: the next load or analysis reads it again.
        }
      },
      exportVideo: (burnCaptions = false) =>
        run({ type: 'export_started' }, async (id) => ({
          type: 'export_settled',
          result: await api.exportVideo(id, burnCaptions),
        })),
      transcribe: () =>
        run({ type: 'transcript_started' }, async (id) => ({
          type: 'transcript_settled',
          transcript: await api.transcribe(id),
        })),
      trim: (start, end) =>
        run({ type: 'trim_started' }, async (id) => {
          const history = await api.trim(id, start, end)
          const [timeline, review] = await Promise.all([api.getState(id), reviewOf(id)])
          return {
            type: 'trim_settled',
            start,
            end,
            sync: { history, timeline, ...review, ...NOTHING_WAITING },
          }
        }),
      review: (itemId, action) =>
        run({ type: 'review_started' }, async (id) => {
          // The reply is the fresh queue: only the timeline and the history are left to read.
          let review: ReviewReply
          try {
            review = await api.reviewItem(id, itemId, action)
          } catch (error) {
            // The item is gone (the queue moved on): a full resync brings the fresh queue.
            if (!(error instanceof ApiError && error.status === 404)) throw error
            return { type: 'review_settled', sync: await sync(id), gone: true }
          }
          const [timeline, history] = await Promise.all([api.getState(id), api.getHistory(id)])
          return {
            type: 'review_settled',
            sync: { timeline, history, review, reviewError: null, ...NOTHING_WAITING },
            gone: false,
          }
        }),
      accept: () =>
        run({ type: 'accept_started' }, async (id) => {
          const before = timelineNow()
          const reply = await api.acceptPreview(id)
          const synced = await sync(id)
          // An accepted "remove the second clip" (F-62) moves every clip after it.
          const tracks = await tracksIfClipsMoved(id, before, synced.timeline)
          return { type: 'preview_settled', reply, sync: synced, tracks }
        }),
      reject: () =>
        run({ type: 'reject_started' }, async (id) => {
          const reply = await api.rejectPreview(id)
          return { type: 'preview_settled', reply, sync: await sync(id) }
        }),
      target: (target) =>
        run({ type: 'target_started' }, async (id) => {
          const reply = await api.addTarget(id, target)
          // The mask is written now: a read that fails after this must not say the target
          // failed. What could be read is shown, and the chat says what couldn't be.
          const [synced, read] = await Promise.allSettled([sync(id), api.getTracks(id)])
          const failed = [synced, read].find(
            (r): r is PromiseRejectedResult => r.status === 'rejected',
          )
          return {
            type: 'target_settled',
            reply,
            sync: synced.status === 'fulfilled' ? synced.value : null,
            tracks: read.status === 'fulfilled' ? read.value.tracks : null,
            refreshError: failed ? errorText(failed.reason) : null,
          }
        }),
      close() {
        if (dispatch({ type: 'closed' })) window.history.replaceState(null, '', ' ')
      },
    }
  }, [api, dispatch])

  const project = session.status === 'open' ? session.project : null
  const videoUrl = project?.videoUrl ?? null
  const openId = project?.detail.info.project_id ?? null

  // An uploaded file plays from an object URL; free it when the project is replaced.
  useEffect(() => {
    if (!videoUrl?.startsWith('blob:')) return
    return () => URL.revokeObjectURL(videoUrl)
  }, [videoUrl])

  // What the server doesn't keep (notes, the export link, the transcript being shown) is kept in
  // this browser, so a reload brings it back. Only for projects a reload can reopen.
  const saveable = project !== null && openId !== null && !!api.videoUrl(openId)
  useEffect(() => {
    if (!saveable || project === null || openId === null) return
    storeSaved(openId, toSaved(project, loadSaved(openId)))
  }, [saveable, project, openId])

  // A project the server can serve again is kept in the address, so a reload reopens it.
  useEffect(() => {
    if (openId === null || !api.videoUrl(openId)) return
    window.history.replaceState(null, '', `${HASH_PREFIX}${encodeURIComponent(openId)}`)
  }, [api, openId])

  useEffect(() => {
    const id = projectInHash(window.location.hash)
    if (!id) return
    void commands.open(id).then(() => {
      // A project that's gone shouldn't be retried on every reload.
      if (current.current.status !== 'open') window.history.replaceState(null, '', ' ')
    })
  }, [commands])

  // The address changed by hand, a link or Back (dry run 3, bug 9): open the project it names,
  // or go back to the start screen when it names none. Our own replaceState calls don't fire
  // this. When the change can't happen (busy, or the project is gone), the address goes back
  // to what's on screen, so it never names a project that isn't shown.
  useEffect(() => {
    const shownId = () =>
      current.current.status === 'open' ? current.current.project.detail.info.project_id : null
    const putBack = () => {
      const id = shownId()
      window.history.replaceState(
        null,
        '',
        id && api.videoUrl(id) ? `${HASH_PREFIX}${encodeURIComponent(id)}` : ' ',
      )
    }
    function onHashChange() {
      const id = projectInHash(window.location.hash)
      if (id === shownId()) return
      if (id) {
        void commands.open(id).then(() => {
          if (shownId() !== id && current.current.status !== 'opening') putBack()
        })
      } else {
        commands.close()
        if (shownId() !== null) putBack()
      }
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [api, commands])

  // F-15: the masked targets' shapes for the preview, read again whenever the masks, the tracks
  // or the video change, whatever changed them (chat, undo, a hand edit, a clip reorder). Never
  // holding the project: the cached shapes first, then the server makes any missing ones. A
  // server that can't make shapes (503: no VIBE_SEGMENTER) isn't asked again; the preview keeps
  // the boxes, and the export says what it used.
  const masks = project?.timeline.masks
  const hasMasks = Object.values(masks ?? {}).some((spans) => spans.length > 0)
  const shapesKey =
    openId === null || !hasMasks
      ? null
      : `${openId}|${videoUrl}|${project?.tracks.length ?? 0}|${JSON.stringify(masks)}`
  const noSegmenter = useRef(false)
  useEffect(() => {
    if (openId === null || shapesKey === null) return
    let live = true
    const loaded = (reply: ShapesReply) => {
      if (live) dispatch({ type: 'shapes_loaded', projectId: openId, shapes: reply.shapes })
    }
    void api
      .getShapes(openId)
      .then(loaded, () => undefined)
      .then(() => {
        if (!live || noSegmenter.current) return
        return api.makeShapes(openId).then(loaded, (error: unknown) => {
          if (error instanceof ApiError && error.status === 503) noSegmenter.current = true
        })
      })
    return () => {
      live = false
    }
  }, [api, dispatch, openId, shapesKey])

  return { session, commands }
}
