import type {
  ChatRecord,
  ChatReply,
  CorrectBoxReply,
  Effect,
  Diarization,
  ExportReply,
  HistoryEntry,
  HistoryReply,
  PreviewReply,
  ProjectDetail,
  ReviewReply,
  Selection,
  ShapeFrame,
  StepReport,
  TargetReply,
  TimelineState,
  Track,
  Transcript,
} from '../api/types'
import { isTrim } from '../components/history'
import { formatAt, toScreen } from '../components/timeline'

type EffectType = Effect['type']
import { restoredExport, withNotes, type SavedProject } from './saved'

/**
 * The editing session as one explicit state machine.
 *
 * Before this, the UI kept a handful of independent flags (`project`, `uploading`, `thinking`,
 * `uploadError`...) and every new slow action added another flag plus rules about which
 * combinations were allowed. Here a session is in exactly one state, a project does exactly one
 * thing at a time (the server enforces the same with 409), and `transition` is the only place
 * that says which event is legal when. An illegal event returns the same object, so callers can
 * tell it was refused.
 *
 *   empty ──open_started──► opening ──open_succeeded──► open(idle)
 *     ▲                        │                          │  ▲
 *     └──────open_failed───────┘        *_started ────────┘  └──── *_settled / activity_failed
 *                         (requesting | undoing | redoing | analysing | transcribing | exporting | reviewing
 *                          | targeting)
 */

export type ChatEntry =
  | { kind: 'user'; id: string; text: string }
  | {
      kind: 'agent'
      id: string
      requestId: string
      status: ChatReply['status']
      text: string
      steps: StepReport[]
    }
  /** The request itself failed (network, server error). Nothing was changed. */
  | { kind: 'error'; id: string; text: string }
  /** Something the UI did, not the agent: an undo, a redo, an analysis. */
  | { kind: 'note'; id: string; text: string }

/** What an open project is doing right now. One thing at a time, like the server. */
export type Activity =
  | { kind: 'idle' }
  | { kind: 'requesting'; text: string }
  | { kind: 'undoing' }
  | { kind: 'redoing' }
  | { kind: 'analysing' }
  | { kind: 'transcribing' }
  | { kind: 'exporting' }
  | { kind: 'reviewing' }
  /** A hand edit from the player: removing the masks a person clicked (F-42). */
  | { kind: 'removing'; label: string }
  | { kind: 'trimming' }
  /** Applying or discarding the waiting cut or keep (F-44). */
  | { kind: 'accepting' }
  | { kind: 'rejecting' }
  /** A click or a drawn box in the player (F-14): a drawn box is followed, which takes a while. */
  | { kind: 'targeting' }
  /** Hand fixes on a selected mask (F-42): a new effect, or its box moved on this frame. */
  | { kind: 'restyling'; label: string; effect: EffectType }
  | { kind: 'correcting'; label: string }

export type ExportState =
  | { kind: 'none' }
  /** `stale`: the timeline changed after this file was rendered. */
  | { kind: 'ready'; result: ExportReply; stale: boolean }
  | { kind: 'failed'; message: string }

/**
 * The review queue (F-41) is extra reading: when it can't be read, `review` is null and
 * `reviewError` says why, and the rest of the project still loads.
 */
export interface ReviewData {
  review: ReviewReply | null
  reviewError: string | null
}

/** The cut or keep waiting for a go-ahead, as the server holds it (F-44); null when none. */
export interface PendingData {
  pending: PreviewReply | null
  /** Reading it failed (anything but "none waiting"): the project still opens, requests wait
   * as if one were waiting, and only a discard is offered. */
  pendingError: string | null
}

/** What the server knows about a project, fetched together when it opens. */
export interface Snapshot extends ReviewData, PendingData {
  detail: ProjectDetail
  videoUrl: string
  timeline: TimelineState
  history: HistoryReply
  tracks: Track[]
  analysed: boolean
  /** Analysed, but with other vision settings than Settings has now. */
  outdated?: boolean
  messages: ChatRecord[]
  /** What this browser kept from an earlier visit (saved.ts): notes and the export link. */
  saved?: SavedProject | null
  /** Who spoke when (F-32), or null when the video was never diarized. */
  speakers?: Diarization | null
}

export interface OpenProject extends ReviewData, PendingData {
  detail: ProjectDetail
  videoUrl: string
  timeline: TimelineState
  history: HistoryReply
  tracks: Track[]
  analysed: boolean
  /** Analysed, but with other vision settings than Settings has now: the header offers to
   * analyse again. */
  outdated?: boolean
  /** The video's transcript (F-31), once it has been asked for in this session. */
  transcript: Transcript | null
  /** Who spoke when (F-32), cached on the server; null when the video was never diarized. */
  speakers?: Diarization | null
  /** Masked targets' shapes by track id (F-15): the preview clips their effect to them. */
  shapes: Record<string, ShapeFrame[]>
  chat: ChatEntry[]
  activity: Activity
  export: ExportState
  /** What the user pointed at for their next chat message (F-66), or null. Sent with it, and
   * cleared once a request that used it is applied or proposed. */
  selection: Selection | null
}

export type Session =
  | { status: 'empty'; error: string | null }
  /** Uploading or reopening. `fallback` is the project that stays on screen meanwhile. */
  | { status: 'opening'; label: string; fallback: OpenProject | null }
  | { status: 'open'; project: OpenProject; error: string | null }

/** The timeline, its history and the review queue travel together, so they can't drift apart. */
export interface Sync extends ReviewData, PendingData {
  timeline: TimelineState
  history: HistoryReply
}

export type SessionEvent =
  | { type: 'open_started'; label: string }
  | { type: 'open_succeeded'; snapshot: Snapshot }
  | { type: 'open_failed'; message: string }
  | { type: 'closed' }
  | { type: 'request_started'; text: string }
  /** `tracks`: read again when the request carried a selection, since a drawn box it followed
   * is a new hand-drawn track the player needs to draw its mask, and when it moved, removed or
   * brought back clips (F-62), since each clip's tracks move with it. */
  | { type: 'request_settled'; reply: ChatReply; sync: Sync; tracks?: Track[] }
  /** The user pointed at something to talk about (F-66), or took it back (`null`). */
  | { type: 'selection_set'; selection: Selection | null }
  | { type: 'undo_started' }
  | { type: 'redo_started' }
  /** `tracks`: read again when the clips moved (F-62 phase 2), since their times moved too. */
  | { type: 'history_settled'; sync: Sync; tracks?: Track[] }
  | { type: 'remove_started'; label: string }
  | { type: 'remove_settled'; sync: Sync }
  /** A selected mask's effect changed by hand (F-42). */
  | { type: 'restyle_started'; label: string; effect: EffectType }
  | { type: 'restyle_settled'; sync: Sync }
  /** A selected mask's box moved by hand (F-42). Like `target_settled`: the edit is written once
   * the server replied, so a `sync` or `tracks` that couldn't be read afterwards is null and
   * `refreshError` says why. `tracks` come back because the correction is a new hand-drawn track. */
  | { type: 'correct_started'; label: string }
  | {
      type: 'correct_settled'
      reply: CorrectBoxReply
      sync: Sync | null
      tracks: Track[] | null
      refreshError: string | null
    }
  | { type: 'analysis_started' }
  /**
   * `quiet`: the analysis the UI starts by itself after an upload, on a server that can't analyse.
   * Nothing to say in the chat: the header still offers "Analyse video".
   */
  | ({
      type: 'analysis_settled'
      analysed: boolean
      outdated?: boolean
      tracks: Track[]
      quiet?: boolean
    } & ReviewData)
  /** Whether the analysis still matches Settings' vision thresholds, read after they changed. */
  | { type: 'analysis_checked'; outdated: boolean }
  /** Shapes arrived for a project (F-15). Not an activity: they come in while it is idle. */
  | { type: 'shapes_loaded'; projectId: string; shapes: Record<string, ShapeFrame[]> }
  | { type: 'transcript_started' }
  | { type: 'transcript_settled'; transcript: Transcript }
  | { type: 'export_started' }
  | { type: 'export_settled'; result: ExportReply }
  | { type: 'trim_started' }
  | { type: 'trim_settled'; sync: Sync; start: number; end: number }
  | { type: 'accept_started' }
  | { type: 'reject_started' }
  /** The waiting edit was applied or discarded; `reply` says which, in the chat's words.
   * `tracks`: read again when an accepted clip removal moved the clips after it (F-62). */
  | { type: 'preview_settled'; reply: ChatReply; sync: Sync; tracks?: Track[] }
  | { type: 'review_started' }
  | { type: 'review_settled'; sync: Sync; gone: boolean }
  | { type: 'target_started' }
  /** `tracks` come back too: a followed box is a new hand-drawn track. The mask is written once
   * the server replied, so a `sync` or `tracks` that couldn't be read afterwards is null (the old
   * one is kept) and `refreshError` says why, instead of the target being reported as failed. */
  | {
      type: 'target_settled'
      reply: TargetReply
      sync: Sync | null
      tracks: Track[] | null
      refreshError: string | null
    }
  /** The activity in flight failed. `sync`, when the server could still be read, is the truth.
   * `quiet`: one the UI started by itself (bringing a transcript back on reopen), so the chat
   * says nothing and the button that starts it stays offered. */
  | { type: 'activity_failed'; message: string; sync?: Sync; quiet?: boolean }

export const initialSession: Session = { status: 'empty', error: null }

const IDLE: Activity = { kind: 'idle' }

export function transition(session: Session, event: SessionEvent): Session {
  switch (event.type) {
    case 'open_started':
      if (session.status === 'opening') return session
      if (session.status === 'open' && session.project.activity.kind !== 'idle') return session
      return {
        status: 'opening',
        label: event.label,
        fallback: session.status === 'open' ? session.project : null,
      }
    case 'open_succeeded':
      if (session.status !== 'opening') return session
      return { status: 'open', project: fromSnapshot(event.snapshot), error: null }
    case 'open_failed':
      if (session.status !== 'opening') return session
      return session.fallback
        ? { status: 'open', project: session.fallback, error: event.message }
        : { status: 'empty', error: event.message }
    case 'closed':
      if (session.status !== 'open' || session.project.activity.kind !== 'idle') return session
      return initialSession
    default:
      if (session.status !== 'open') return session
      return withProject(session, projectTransition(session.project, event))
  }
}

type ProjectEvent = Exclude<
  SessionEvent,
  { type: 'open_started' | 'open_succeeded' | 'open_failed' | 'closed' }
>

function projectTransition(project: OpenProject, event: ProjectEvent): OpenProject {
  const { activity } = project
  const idle = activity.kind === 'idle'
  switch (event.type) {
    case 'request_started':
      if (!idle || waiting(project)) return project
      return {
        ...project,
        activity: { kind: 'requesting', text: event.text },
        chat: [...project.chat, { kind: 'user', id: nextId(project), text: event.text }],
      }
    case 'request_settled': {
      if (activity.kind !== 'requesting') return project
      const { reply } = event
      // A question or a refusal keeps it, so the user can rephrase and send again.
      const used = reply.status === 'applied' || reply.status === 'preview'
      return synced(
        {
          ...project,
          activity: IDLE,
          tracks: event.tracks ?? project.tracks,
          selection: used ? null : project.selection,
          chat: [
            ...project.chat,
            {
              kind: 'agent',
              id: nextId(project),
              requestId: reply.request_id,
              status: reply.status,
              text: reply.reply,
              steps: reply.steps ?? [],
            },
          ],
        },
        event.sync,
      )
    }
    case 'undo_started':
      if (!idle || waiting(project) || !project.history.can_undo) return project
      return { ...project, activity: { kind: 'undoing' } }
    case 'redo_started':
      if (!idle || waiting(project) || !project.history.can_redo) return project
      return { ...project, activity: { kind: 'redoing' } }
    case 'history_settled': {
      if (activity.kind !== 'undoing' && activity.kind !== 'redoing') return project
      const verb = activity.kind === 'undoing' ? 'Undid' : 'Redid'
      const what = changedRequest(project.history, event.sync.history)
      const text = what ? `${verb}: ${what}${/[.!?]$/.test(what) ? '' : '.'}` : `${verb} the last request.`
      return synced(
        {
          ...project,
          activity: IDLE,
          chat: [...project.chat, { kind: 'note', id: nextId(project), text }],
          ...(event.tracks && { tracks: event.tracks }),
        },
        event.sync,
      )
    }
    case 'remove_started':
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'removing', label: event.label } }
    case 'remove_settled': {
      if (activity.kind !== 'removing') return project
      const text = `Removed the blur on ${activity.label}. Undo brings it back.`
      return synced(
        {
          ...project,
          activity: IDLE,
          chat: [...project.chat, { kind: 'note', id: nextId(project), text }],
        },
        event.sync,
      )
    }
    case 'restyle_started':
      if (!idle || waiting(project)) return project
      return {
        ...project,
        activity: { kind: 'restyling', label: event.label, effect: event.effect },
      }
    case 'restyle_settled': {
      if (activity.kind !== 'restyling') return project
      const text = `Changed the mask on ${activity.label} to ${EFFECT_NAME[activity.effect]}. Undo brings the old effect back.`
      return synced(
        {
          ...project,
          activity: IDLE,
          chat: [...project.chat, { kind: 'note', id: nextId(project), text }],
        },
        event.sync,
      )
    }
    case 'correct_started':
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'correcting', label: event.label } }
    case 'correct_settled': {
      if (activity.kind !== 'correcting') return project
      const text = `Moved the box on ${activity.label} at ${formatAt(event.reply.t)}. Undo puts it back.`
      const said: OpenProject = {
        ...project,
        activity: IDLE,
        tracks: event.tracks ?? project.tracks,
        chat: [...project.chat, { kind: 'note', id: nextId(project), text }],
      }
      const settled: OpenProject = event.refreshError
        ? {
            ...said,
            chat: [
              ...said.chat,
              {
                kind: 'error',
                id: nextId(said),
                text:
                  "The box is moved, but the player couldn't be refreshed: " +
                  `${event.refreshError}. Reopen the project to see it.`,
              },
            ],
          }
        : said
      return event.sync ? synced(settled, event.sync) : settled
    }
    case 'analysis_started':
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'analysing' } }
    case 'analysis_settled': {
      if (activity.kind !== 'analysing') return project
      const count = event.tracks.length
      const text = event.analysed
        ? `Analysed the video: ${count} ${count === 1 ? 'target' : 'targets'} found.`
        : 'The video could not be analysed.'
      const quiet = event.quiet === true && !event.analysed
      return {
        ...project,
        activity: IDLE,
        analysed: event.analysed,
        outdated: event.outdated === true,
        tracks: event.tracks,
        review: event.review,
        reviewError: event.reviewError,
        chat: quiet ? project.chat : [...project.chat, { kind: 'note', id: nextId(project), text }],
      }
    }
    case 'analysis_checked':
      return { ...project, outdated: project.analysed && event.outdated }
    case 'shapes_loaded':
      if (event.projectId !== project.detail.info.project_id) return project
      return { ...project, shapes: event.shapes }
    case 'transcript_started':
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'transcribing' } }
    case 'transcript_settled':
      if (activity.kind !== 'transcribing') return project
      return { ...project, activity: IDLE, transcript: event.transcript }
    case 'export_started':
      // The player shows the proposed edit; an export now would leave it out.
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'exporting' } }
    case 'export_settled':
      if (activity.kind !== 'exporting') return project
      return {
        ...project,
        activity: IDLE,
        export: { kind: 'ready', result: event.result, stale: false },
      }
    case 'trim_started':
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'trimming' } }
    case 'trim_settled': {
      if (activity.kind !== 'trimming') return project
      // On screen as it was when the handles were dragged, as the Trim button said it (bug 3).
      const shown = (t: number) => formatAt(toScreen(project.timeline, t))
      const text = `Trimmed to ${shown(event.start)}–${shown(event.end)}.`
      return synced(
        { ...project, activity: IDLE, chat: [...project.chat, { kind: 'note', id: nextId(project), text }] },
        event.sync,
      )
    }
    case 'accept_started':
      // A proposal the timeline no longer allows can't be applied, only discarded.
      if (!idle || !project.pending || project.pending.problem) return project
      return { ...project, activity: { kind: 'accepting' } }
    case 'reject_started':
      if (!idle || !waiting(project)) return project
      return { ...project, activity: { kind: 'rejecting' } }
    case 'preview_settled': {
      if (activity.kind !== 'accepting' && activity.kind !== 'rejecting') return project
      const { reply } = event
      const settled: ChatEntry = {
        kind: 'agent',
        id: '',
        requestId: reply.request_id,
        status: reply.status,
        text: reply.reply,
        steps: reply.steps ?? [],
      }
      // The proposal's own chat entry becomes its outcome; there is one line per request.
      const index = project.chat.findLastIndex(
        (entry) => entry.kind === 'agent' && entry.requestId === reply.request_id,
      )
      const chat =
        index < 0
          ? [...project.chat, { ...settled, id: nextId(project) }]
          : project.chat.map((entry, i) => (i === index ? { ...settled, id: entry.id } : entry))
      return synced(
        { ...project, activity: IDLE, chat, ...(event.tracks && { tracks: event.tracks }) },
        event.sync,
      )
    }
    case 'review_started':
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'reviewing' } }
    case 'review_settled':
      if (activity.kind !== 'reviewing') return project
      return synced(
        {
          ...project,
          activity: IDLE,
          chat: event.gone
            ? [
                ...project.chat,
                {
                  kind: 'note',
                  id: nextId(project),
                  text: 'That stretch was already handled. The review queue was refreshed.',
                },
              ]
            : project.chat,
        },
        event.sync,
      )
    case 'selection_set':
      return { ...project, selection: event.selection }
    case 'target_started':
      if (!idle || waiting(project)) return project
      return { ...project, activity: { kind: 'targeting' } }
    case 'target_settled': {
      if (activity.kind !== 'targeting') return project
      const said: OpenProject = {
        ...project,
        activity: IDLE,
        tracks: event.tracks ?? project.tracks,
        chat: [...project.chat, { kind: 'note', id: nextId(project), text: event.reply.reply }],
      }
      const settled: OpenProject = event.refreshError
        ? {
            ...said,
            chat: [
              ...said.chat,
              {
                kind: 'error',
                id: nextId(said),
                text:
                  "The mask is applied, but the player couldn't be refreshed: " +
                  `${event.refreshError}. Reopen the project to see it.`,
              },
            ],
          }
        : said
      return event.sync ? synced(settled, event.sync) : settled
    }
    case 'activity_failed': {
      if (idle) return project
      const failed: OpenProject = event.quiet
        ? { ...project, activity: IDLE }
        : activity.kind === 'exporting'
          ? { ...project, activity: IDLE, export: { kind: 'failed', message: event.message } }
          : {
              ...project,
              activity: IDLE,
              chat: [
                ...project.chat,
                { kind: 'error', id: nextId(project), text: failureText(activity, event.message) },
              ],
            }
      return event.sync ? synced(failed, event.sync) : failed
    }
  }
}

function fromSnapshot(snapshot: Snapshot): OpenProject {
  const chat: ChatEntry[] = snapshot.messages.flatMap((message, index): ChatEntry[] => [
    { kind: 'user', id: `m${index}u`, text: message.text },
    {
      kind: 'agent',
      id: `m${index}a`,
      requestId: message.request_id,
      status: message.status,
      text: message.reply,
      steps: message.steps ?? [],
    },
  ])
  return {
    detail: snapshot.detail,
    videoUrl: snapshot.videoUrl,
    timeline: snapshot.timeline,
    history: snapshot.history,
    tracks: snapshot.tracks,
    analysed: snapshot.analysed,
    outdated: snapshot.outdated === true,
    review: snapshot.review,
    reviewError: snapshot.reviewError,
    pending: snapshot.pending,
    pendingError: snapshot.pendingError,
    transcript: null,
    speakers: snapshot.speakers ?? null,
    shapes: {},
    chat: withNotes(chat, snapshot.saved?.notes ?? []),
    activity: IDLE,
    export: restoredExport(snapshot.saved?.export ?? null, snapshot.timeline),
    selection: null,
  }
}

const withProject = (
  session: Extract<Session, { status: 'open' }>,
  project: OpenProject,
): Session => (project === session.project ? session : { ...session, project, error: null })

/** Takes the server's timeline and history, and marks a finished export stale if they moved. */
function synced(project: OpenProject, sync: Sync): OpenProject {
  const moved = JSON.stringify(sync.timeline) !== JSON.stringify(project.timeline)
  const exported =
    moved && project.export.kind === 'ready' ? { ...project.export, stale: true } : project.export
  return {
    ...project,
    timeline: sync.timeline,
    history: sync.history,
    review: sync.review,
    reviewError: sync.reviewError,
    pending: sync.pending,
    pendingError: sync.pendingError,
    export: exported,
  }
}

const nextId = (project: OpenProject) => `e${project.chat.length}`

const EFFECT_NAME: Record<EffectType, string> = {
  blur: 'a blur',
  pixelate: 'pixelation',
  box: 'a black box',
  remove: 'a removal (filled with the background in the export)',
}

const KIND_LABEL: Record<string, string> = {
  confirm_mask: 'a review confirmation',
  cut: 'a cut',
  uncut: 'an uncut',
  add_mask: 'a mask',
  remove_mask: 'a mask removal',
  set_effect: 'an effect change',
  mute: 'a mute',
  unmute: 'an unmute',
  add_audio_filter: 'an audio filter',
  remove_audio_filter: 'an audio filter removal',
  add_rule: 'a rule',
  remove_rule: 'a rule removal',
  // Clips (F-62 phase 2): "Undid: move_clip." leaked the op's name (dry run 3, bug 10).
  move_clip: 'a clip move',
  add_clip: 'an added clip',
  remove_clip: 'a clip removal',
}
/** The edits in words. A kind this list doesn't know yet still reads as words, never as an
 * op name with underscores. */
const named = (entry: HistoryEntry) =>
  isTrim(entry)
    ? 'a trim'
    : [...new Set(entry.kinds.map((k) => KIND_LABEL[k] ?? k.replaceAll('_', ' ')))].join(', ')

/** What the request whose status flipped between two histories was, in the user's words. */
function changedRequest(before: HistoryReply, after: HistoryReply): string | null {
  const was = new Map(before.requests.map((r) => [r.request_id, r.status]))
  const changed = after.requests.find((r) => was.get(r.request_id) !== r.status)
  if (!changed) return null
  return changed.text ? `"${changed.text}"` : (changed.reply ?? named(changed))
}

function failureText(activity: Activity, message: string): string {
  const what: Record<Exclude<Activity['kind'], 'idle' | 'exporting'>, string> = {
    requesting: 'Request failed',
    undoing: 'Undo failed',
    redoing: 'Redo failed',
    analysing: 'Analysis failed',
    transcribing: 'Transcription failed',
    reviewing: 'Review failed',
    removing: 'Removing the blur failed',
    restyling: "Couldn't change the effect",
    correcting: "Couldn't move the box",
    trimming: 'Trim failed',
    accepting: 'Applying the preview failed',
    rejecting: 'Discarding the preview failed',
    targeting: "Couldn't mask that",
  }
  const label = activity.kind === 'idle' || activity.kind === 'exporting' ? '' : what[activity.kind]
  return `${label}: ${message}`
}

// --- What the UI may do, derived from the one state ------------------------------------------

export const openProject = (session: Session): OpenProject | null =>
  session.status === 'open' ? session.project : session.status === 'opening' ? session.fallback : null

/** True while nothing else can start: opening a project, or the open one is busy. */
export const isBusy = (session: Session): boolean =>
  session.status === 'opening' ||
  (session.status === 'open' && session.project.activity.kind !== 'idle')

const idleProject = (session: Session): OpenProject | null =>
  session.status === 'open' && session.project.activity.kind === 'idle' ? session.project : null

/** A new request, an undo or a redo waits while a cut or keep waits for its go-ahead (F-44). */
/** Something waits for a go-ahead, or it couldn't be read whether something does. */
const waiting = (project: OpenProject): boolean =>
  project.pending !== null || project.pendingError !== null

const idleAndSettled = (session: Session): OpenProject | null => {
  const project = idleProject(session)
  return project && !waiting(project) ? project : null
}

export const canSend = (session: Session): boolean => idleAndSettled(session) !== null
export const canUndo = (session: Session): boolean => !!idleAndSettled(session)?.history.can_undo
export const canRedo = (session: Session): boolean => !!idleAndSettled(session)?.history.can_redo
/** True when a waiting cut or keep can be accepted or discarded right now. */
export const canDecide = (session: Session): boolean => {
  const project = idleProject(session)
  return project !== null && waiting(project)
}
export const canExport = (session: Session): boolean => idleAndSettled(session) !== null
export const canEditByHand = (session: Session): boolean => idleAndSettled(session) !== null
export const canOpen = (session: Session): boolean => !isBusy(session)

const ACTIVITY_LABEL: Record<Activity['kind'], string | null> = {
  idle: null,
  requesting: 'Working on it…',
  undoing: 'Undoing…',
  redoing: 'Redoing…',
  analysing: 'Analysing the video…',
  transcribing: 'Waiting for the transcript…',
  exporting: 'Rendering the export…',
  reviewing: 'Applying review…',
  removing: 'Removing the blur…',
  restyling: 'Changing the effect…',
  correcting: 'Moving the box…',
  trimming: 'Trimming…',
  accepting: 'Applying the preview…',
  rejecting: 'Discarding the preview…',
  targeting: 'Following your target…',
}

/** One line saying what's in flight, or null when idle. */
export function busyLabel(session: Session): string | null {
  if (session.status === 'opening') return session.label
  if (session.status === 'open') return ACTIVITY_LABEL[session.project.activity.kind]
  return null
}

/** Status of each request by id, for marking undone replies in the chat. */
export function requestStatuses(history: HistoryReply): Map<string, 'applied' | 'undone'> {
  return new Map(history.requests.map((r) => [r.request_id, r.status]))
}

/** The request Undo would take back: undo is linear, so it is the latest one still applied. */
export function undoTarget(history: HistoryReply): string | null {
  if (!history.can_undo) return null
  return history.requests.findLast((r) => r.status === 'applied')?.request_id ?? null
}

/*
 * What Redo would bring back, worked out from the statuses alone. The backend keeps redo as a
 * stack (vibe/contract/fold.py `history`): Redo brings back the most recently undone request,
 * and a new request clears the stack. `HistoryReply` doesn't say which request that is, and
 * statuses in log order can't always tell: "A, undo A, B, undo B" and "A, B, undo B, undo A"
 * both read `[A undone, B undone]`, but the first redoes B (A is gone for good) and the second
 * redoes A. What can be told for certain:
 * - an undone request logged before the latest applied one is gone for good: undo is linear,
 *   so it was undone before that applied request was made, and making it cleared redo;
 * - when nothing can be redone, every undone request is gone for good;
 * - when exactly one undone request comes after the latest applied one, Redo brings back that one.
 * Anything else is left unmarked. If the reply ever names the redo target, use it instead.
 */

/** The undone requests logged after the latest one still applied. */
function trailingUndone(history: HistoryReply): HistoryEntry[] {
  const lastApplied = history.requests.findLastIndex((r) => r.status === 'applied')
  return history.requests.slice(lastApplied + 1)
}

/** The request Redo would bring back, or null when there is none or it can't be told for certain. */
export function redoTarget(history: HistoryReply): string | null {
  if (!history.can_redo) return null
  const trailing = trailingUndone(history)
  return trailing.length === 1 ? trailing[0].request_id : null
}

/** Undone requests that Redo can no longer bring back, because a newer request came after them. */
export function undoneForGood(history: HistoryReply): Set<string> {
  const mayRedo = new Set(history.can_redo ? trailingUndone(history).map((r) => r.request_id) : [])
  return new Set(
    history.requests
      .filter((r) => r.status === 'undone' && !mayRedo.has(r.request_id))
      .map((r) => r.request_id),
  )
}
