import type { components } from './generated/schema'

// Types for the UI's side of the API. Where a route exists on the backend, its type comes from
// generated/schema.ts, which `npm run gen:api` builds from backend/src/vibe/api/openapi.json
// (D-009). The generated schema marks fields that have defaults as optional even though the
// server always sends them, so the timeline state stays a hand-written mirror (source of truth:
// backend/src/vibe/contract/state.py) and the reply types below make those fields required.

type Schemas = components['schemas']

export type Health = Schemas['Health']
export type VideoRef = Schemas['VideoRef']
/** One clip of a multi-clip project (F-62): its file. Where it plays now is the timeline's
 * `clips`, since clips can move after edits (phase 2). */
export type ClipRef = Schemas['ClipRef']
export type ProjectInfo = Schemas['ProjectInfo']
export type ProjectDetail = Schemas['ProjectDetail']
export type VideoSummary = Schemas['VideoSummary']
/** One tool call as it ran (F-40). */
export type StepReport = Schemas['StepReport']
/** Reply to a chat request (`POST /api/projects/{id}/requests`). */
export type ChatReply = Schemas['ChatReply']
/** One stored chat exchange (`GET /api/projects/{id}/messages`). */
export type ChatRecord = Schemas['ChatMessage']
export type HistoryEntry = Schemas['HistoryEntry']
export type HistoryReply = Schemas['HistoryReply']
export type AnalysisReply = Schemas['AnalysisReply']
/** A masked target's shape at one keyframe, for the preview (F-15). */
export type ShapeFrame = Schemas['ShapeFrame']
export type ShapesReply = Schemas['ShapesReply']
/** The mask stretches to check (`GET /api/projects/{id}/review`, F-41). */
export type ReviewReply = Schemas['ReviewReply']
export type ReviewItem = Schemas['ReviewItem']
/** Body of `POST /api/projects/{id}/review/{item_id}`. */
export type ReviewAction = Schemas['ReviewAction']
export type ExportReply = Required<Schemas['ExportReply']>
/** The video's transcript with word timestamps (`POST /api/projects/{id}/transcript`, F-31). */
export type Transcript = Schemas['Transcript']
export type Diarization = Schemas['Diarization']
export type SpeakerTurn = Schemas['SpeakerTurn']
/** The Settings page: planner, description judge, Ollama server and keys (`GET /api/settings`). */
export type SettingsReply = Schemas['SettingsReply']
export type SettingsUpdate = Schemas['SettingsUpdate']
export type ModelOption = Schemas['ModelOption']
export type KeyStatus = Schemas['KeyStatus']
export type Setting = Schemas['Setting']
/** The vision thresholds (`SettingsReply.vision`): in use, defaults, and whether the server's
 * .env picks the detectors. */
export type VisionReply = Schemas['VisionReply']
export type VisionNumbers = Schemas['VisionNumbers']
/** A project's opt-in to cloud models (D-017, D-031): `GET/PUT /api/projects/{id}/cloud`. */
export type CloudReply = Schemas['CloudReply']
/** Body of `POST /api/projects/{id}/targets` (F-14): a click (`point`) or a drawn `box`. The
 * generated type marks `effect` and `label` required, but the server has defaults for both. */
export type TargetRequest = Omit<Schemas['TargetRequest'], 'effect' | 'label'> &
  Partial<Pick<Schemas['TargetRequest'], 'effect' | 'label'>>
/** What the user pointed at with a chat message (F-66): a click (`point`) or a drawn `box` on
 * the frame at `t`, both normalized. "blur this" masks it. */
export type Selection = Schemas['PointedAt']
/** What clicking or boxing a target did (F-14). */
export type TargetReply = Required<Schemas['TargetReply']>
/** Body of `POST /api/projects/{id}/masks/correct` (F-42): where a masked target's box really
 * is on the frame at `t`. */
export type CorrectBoxRequest = Schemas['CorrectBoxRequest']
/** What correcting a box did: the corrected copy the masks follow now (F-42). */
export type CorrectBoxReply = Required<Schemas['CorrectBoxReply']>

/** What a proposed edit does to the length (F-44). */
export type PreviewSummary = Schemas['PreviewSummary']
/** A generated look waiting for a go-ahead (F-65): its rendered preview. */
export type LookPreview = Schemas['LookPreview']

/** Normalized `[x1, y1, x2, y2]`, each 0..1. */
export type Box = [number, number, number, number]

export interface Keyframe {
  t: number
  box: Box
  conf: number
  state: Schemas['Keyframe']['state']
}

export interface Track {
  track_id: string
  label: string
  source: 'detector' | 'user'
  identity?: string | null
  keyframes: Keyframe[]
}

export interface TracksReply {
  analysed: boolean
  /** Analysed with other vision settings than the ones in Settings now: analysing again uses
   * the current ones. Missing from servers older than the vision settings. */
  outdated?: boolean
  tracks: Track[]
}

// --- Contract: derived timeline state (schema_version 3) --------------------------------

/** Source time in seconds. `end: null` means until the end of the video. */
export interface TimeRange {
  start: number
  end: number | null
}

export interface Span extends TimeRange {
  op_id: string
  request_id: string
}

export interface Effect {
  /** `remove` (F-16): the export fills the target's place with the background; the player can't,
   * so it only marks the spot (see Player.module.css `.remove`). */
  type: 'blur' | 'pixelate' | 'box' | 'remove'
  padding: number
  strength: number | null
}

export interface MaskSpan extends Span {
  effect: Effect
}

export interface MuteSpan extends Span {
  /** Null = all audio. */
  speaker: string | null
}

export interface AudioFilterSpan extends Span {
  filter: 'denoise' | 'isolate_voice'
  strength: number | null
}

/** Where a generated look (F-65, `apply_look`) is in effect: the code it runs, by hash. */
export interface LookSpan extends Span {
  code_sha256: string
  description: string
}

/** What a background edit (F-63) does to everything but the people. */
export interface BackgroundEffect {
  type: 'blur' | 'color'
  /** Blur only: 0 = lightest, 1 = strongest. Null = the default. */
  strength: number | null
  /** Color only: "#rrggbb". */
  color: string | null
}

/** Where the background is changed (F-63, `set_background`): everything except the tracks
 * labelled `keep` (the people) gets `effect`. */
export interface BackgroundSpan extends Span {
  keep: string
  effect: BackgroundEffect
}

export interface Rule {
  rule_id: string
  category: string
  except_identities: string[]
  effect: Effect
  time_range: TimeRange | null
}

export interface TimelineState {
  schema_version: number
  /** Per track id: when it's masked and how. */
  masks: Record<string, MaskSpan[]>
  /** Per track id: the source-time spans a person confirmed in the review queue (F-41). */
  reviewed: Record<string, Span[]>
  cuts: TimeRange[]
  mutes: MuteSpan[]
  audio_filters: AudioFilterSpan[]
  rules: Rule[]
  /** Generated looks (F-65, schema_version 2), in the order they run. The player can't draw
   * them (the export does). Missing from servers older than schema_version 2. */
  looks?: LookSpan[]
  /** Background edits (F-63, schema_version 3), sorted by start, never overlapping. Missing from
   * servers older than schema_version 3. */
  background?: BackgroundSpan[]
  /** A multi-clip project's clips in their current order, in project time (F-62 phase 2).
   * Missing or empty: the project is one video. */
  clips?: ClipSpan[]
}

/** Where one clip plays now (F-62 phase 2, D-032). */
export interface ClipSpan {
  clip_id: string
  start: number
  end: number
}

/**
 * A cut or keep waiting to be accepted or rejected (`GET /api/projects/{id}/preview`, F-44).
 * `state` is the timeline as it would be, which the player previews; `problem` is set when the
 * timeline moved on and the edit can only be discarded.
 */
export type PreviewReply = Omit<Schemas['PreviewReply'], 'state'> & { state: TimelineState }
