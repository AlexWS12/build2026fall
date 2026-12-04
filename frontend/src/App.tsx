import { useEffect, useMemo, useRef, useState } from 'react'
import { defaultClient, type ApiClient } from './api'
import type { Diarization, ProjectInfo, TimelineState } from './api/types'
import styles from './App.module.css'
import { ChatPanel } from './components/ChatPanel'
import { Landing } from './components/Landing'
import { Logo } from './components/Logo'
import { Player, type PlayerHandle } from './components/Player'
import { ReviewPanel } from './components/ReviewPanel'
import { SettingsDialog } from './components/SettingsDialog'
import { StatusBadge } from './components/StatusBadge'
import { correctedFrom, formatTime } from './components/timeline'
import { TimelineView, type ClipLaneItem } from './components/TimelineView'
import { Toolbar } from './components/Toolbar'
import { TranscriptPanel } from './components/TranscriptPanel'
import {
  busyLabel,
  canEditByHand,
  canDecide,
  canExport,
  canOpen,
  canRedo,
  canSend,
  canUndo,
  openProject,
  requestStatuses,
} from './state/session'
import { useSession } from './state/useSession'

/** The start screen until a project is open, then the editor, around one session (state/session.ts). */
function App({ api = defaultClient }: { api?: ApiClient }) {
  const { session, commands } = useSession(api)
  const project = openProject(session)
  const player = useRef<PlayerHandle>(null)

  // Both belong to one video: readings taken from a previous one are ignored.
  const [measured, setMeasured] = useState<{ url: string; seconds: number } | null>(null)
  const [position, setPosition] = useState<{ url: string; seconds: number } | null>(null)
  const [focusedRequest, setFocusedRequest] = useState<string | null>(null)
  /** The target the pointer is on in the timeline or the review list, outlined in the player. */
  const [hoveredTrack, setHoveredTrack] = useState<string | null>(null)
  const [recent, setRecent] = useState<ProjectInfo[]>([])
  const [settingsOpen, setSettingsOpen] = useState(false)

  // Refreshed whenever the start screen comes back, so a project just made is listed.
  const onStartScreen = project === null
  useEffect(() => {
    if (!onStartScreen) return
    let active = true
    api.listProjects().then(
      (projects) => active && setRecent(projects),
      () => {}, // The status badge already says when the backend is down.
    )
    return () => {
      active = false
    }
  }, [api, onStartScreen])

  const undone = useMemo(() => {
    const ids = new Set<string>()
    if (project) {
      for (const [id, status] of requestStatuses(project.history)) {
        if (status === 'undone') ids.add(id)
      }
    }
    return ids
  }, [project])

  const opening = session.status === 'opening' ? session.label : null
  const error = session.status === 'opening' ? null : session.error

  const settingsButton = (
    <button
      type="button"
      className={styles.iconButton}
      aria-label="Settings"
      title="Settings: models, API keys and cloud models"
      onClick={() => setSettingsOpen(true)}
    >
      <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="3" />
        <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
      </svg>
    </button>
  )
  const settings = settingsOpen && (
    <SettingsDialog
      api={api}
      projectId={project?.detail.info.project_id ?? null}
      onClose={() => setSettingsOpen(false)}
      onVisionSaved={() => void commands.checkAnalysis()}
    />
  )

  if (!project) {
    return (
      <>
        <Landing
          status={
            <span className={styles.headerTools}>
              <StatusBadge api={api} />
              {settingsButton}
            </span>
          }
          busy={opening}
          error={error}
          recent={recent}
          onUpload={commands.upload}
          onOpen={commands.open}
          thumbnailUrl={api.videoUrl}
          onRename={async (id, name) => {
            const info = await api.renameProject(id, name)
            setRecent((list) => list.map((p) => (p.project_id === id ? info : p)))
          }}
          onDelete={async (id) => {
            await api.deleteProject(id)
            setRecent((list) => list.filter((p) => p.project_id !== id))
          }}
        />
        {settings}
      </>
    )
  }

  // A multi-clip project's address follows its clip order (F-62 phase 2).
  const videoUrl = withClipOrder(project.videoUrl, project.timeline)
  const measuredDuration = measured && measured.url === videoUrl ? measured.seconds : null
  const time = position && position.url === videoUrl ? position.seconds : 0
  const { video, info } = project.detail
  // A multi-clip project's length is its clips', which an undo of a clip change moves too.
  const clipsEnd = project.timeline.clips?.at(-1)?.end
  const duration = clipsEnd ?? (video.duration || measuredDuration)
  // The header too: the project's details are read when it opens or its clips change, not on
  // undo or redo, so they keep the old length after undoing "+ Add a clip" (dry run 5).
  const length = clipsEnd ?? video.duration
  const speakers = speakersInPlay(project.speakers ?? null, info, project.timeline)
  const activity = session.status === 'open' ? busyLabel(session) : null
  // A box corrected by hand (F-42) is a copy of its track, not another target.
  const targets = new Set(project.tracks.map((t) => correctedFrom(t.track_id))).size
  // A waiting cut or keep is shown as if applied, in the player and on the timeline (F-44).
  const shown = project.pending?.state ?? project.timeline
  // Subtitle links change after a cut or mute, so a cached copy is never reused (F-61).
  const captionKey = editKey(project.timeline)
  const captionsFor = (format: 'srt' | 'vtt', timing: 'output' | 'source') => {
    const url = api.captionsUrl(info.project_id, format, timing)
    return url ? `${url}&v=${captionKey}` : ''
  }
  const deciding = project.activity.kind === 'accepting' || project.activity.kind === 'rejecting'

  return (
    <div className={styles.app}>
      <header className={styles.header}>
        <button
          type="button"
          className={styles.home}
          aria-label="Back to the start screen"
          disabled={!canOpen(session)}
          onClick={commands.close}
        >
          <Logo size={26} />
        </button>
        <span className={styles.rule} aria-hidden="true" />
        <strong className={styles.name}>{shownName(info, project.timeline)}</strong>
        {length > 0 && (
          <span className={styles.meta}>
            {formatTime(length)} · {video.width}×{video.height}
          </span>
        )}
        <div className={styles.headerRight}>
          {error && (
            <span className={styles.error} role="alert">
              {error}
            </span>
          )}
          <StatusBadge api={api} />
          {project.analysed && project.outdated ? (
            <button
              type="button"
              className={styles.pill}
              data-outdated
              title="The vision thresholds changed in Settings. The boxes shown are from the old ones until you analyse again."
              disabled={!canSend(session)}
              onClick={commands.analyse}
            >
              <span className={styles.wide}>Old thresholds · </span>Analyse again
            </button>
          ) : project.analysed ? (
            <span className={styles.pill}>
              Analysed · {targets} {targets === 1 ? 'target' : 'targets'}
            </span>
          ) : (
            <button
              type="button"
              className={styles.pill}
              title="Find people, faces and plates, so they can be blurred"
              disabled={!canSend(session)}
              onClick={commands.analyse}
            >
              <span className={styles.wide}>Not analysed · </span>Analyse video
            </button>
          )}
          <Toolbar
            canUndo={canUndo(session)}
            canRedo={canRedo(session)}
            canExport={canExport(session)}
            exporting={project.activity.kind === 'exporting'}
            exported={project.export}
            history={project.history}
            tracks={project.tracks}
            onUndo={commands.undo}
            onRedo={commands.redo}
            canBurnCaptions={Boolean(project.transcript?.segments.length)}
            onExport={commands.exportVideo}
          />
          {settingsButton}
        </div>
      </header>
      {settings}
      <main className={styles.grid}>
        <Player
          // A new video is a new player: its position and mute state start over.
          key={videoUrl || 'none'}
          src={videoUrl || null}
          aspect={video.height > 0 && video.duration > 0 ? video.width / video.height : null}
          duration={duration}
          state={shown}
          tracks={project.tracks}
          shapes={project.shapes}
          analysed={project.analysed}
          speakers={speakers}
          highlight={hoveredTrack}
          className={styles.player}
          handle={player}
          onTime={(seconds) => setPosition({ url: videoUrl, seconds })}
          onDuration={(seconds) => setMeasured({ url: videoUrl, seconds })}
          onRemoveMasks={(ids, label) => void commands.removeMasks(ids, label)}
          onMaskEffect={(ids, effect, label) => void commands.setMaskEffect(ids, effect, label)}
          onCorrectBox={(correction, label) => void commands.correctBox(correction, label)}
          onTarget={commands.target}
          selection={project.selection}
          onSelect={commands.select}
          editable={canEditByHand(session)}
          previewWaiting={!!project.pending}
          captionsSrc={
            project.transcript?.segments.length ? captionsFor('vtt', 'source') || null : null
          }
          captionsLang={project.transcript?.language ?? undefined}
        />
        <div className={styles.side}>
          <ChatPanel
            className={styles.chat}
            entries={project.chat}
            disabled={false}
            busy={canSend(session) || canDecide(session) ? null : (activity ?? opening)}
            pending={project.pending}
            pendingError={project.pendingError}
            deciding={deciding}
            onAccept={commands.accept}
            onReject={commands.reject}
            undone={undone}
            focusedRequest={focusedRequest}
            selection={project.selection}
            state={shown}
            onClearSelection={() => commands.select(null)}
            onSend={commands.send}
            onFocusRequest={setFocusedRequest}
          />
          <ReviewPanel
            className={styles.sidePanel}
            review={project.review}
            reviewError={project.reviewError}
            tracks={project.tracks}
            state={shown}
            busy={!canSend(session)}
            onSeek={(seconds) => player.current?.seek(seconds)}
            onReview={commands.review}
            onHoverTrack={setHoveredTrack}
          />
          <TranscriptPanel
            className={styles.sidePanel}
            transcript={project.transcript}
            speakers={speakers}
            state={shown}
            // The server holds the project busy while Whisper runs, like any other activity.
            disabled={!canSend(session)}
            busy={project.activity.kind === 'transcribing'}
            error={null}
            captions={{
              srt: captionsFor('srt', 'output'),
              vtt: captionsFor('vtt', 'output'),
            }}
            onTranscribe={commands.transcribe}
          />
        </div>
        <TimelineView
          state={shown}
          duration={duration ?? null}
          tracks={project.tracks}
          time={time}
          focusedRequest={focusedRequest}
          className={styles.timeline}
          onSeek={(seconds) => player.current?.seek(seconds)}
          onFocusRequest={setFocusedRequest}
          onHoverTrack={setHoveredTrack}
          onTrim={(start, end) => void commands.trim(start, end)}
          trimDisabled={!canSend(session)}
          clips={clipLane(project.detail.info, project.timeline)}
          // Clips move, go and come in before or after edits: edits move with them (D-032).
          onReorderClips={(order) => void commands.reorderClips(order)}
          onRemoveClip={(clipId) => void commands.removeClip(clipId)}
          onAddClip={(file) => void commands.addClip(file)}
        />
      </main>
    </div>
  )
}

/**
 * The video's speaker turns (F-32) while they fit what plays: always for one video, and for
 * clips only in the order they were made in. Another order is another joined video, so the
 * turns would land on the wrong voices (the server gives none for it either).
 */
function speakersInPlay(
  speakers: Diarization | null,
  info: ProjectInfo,
  timeline: TimelineState,
): Diarization | null {
  if (!speakers || !timeline.clips?.length) return speakers
  const made = (info.clips ?? []).map((c) => c.clip_id).join(',')
  return timeline.clips.map((c) => c.clip_id).join(',') === made ? speakers : null
}

/**
 * The project's name in the header. A joined project's name is made by the server when it's
 * created ("beach + 2 more"), so after a clip is added, removed or undone the count is redone
 * from the clips there are now (dry run 3, bug 10). A name the user gave stays as it is.
 */
function shownName(info: ProjectInfo, timeline: TimelineState): string {
  const count = timeline.clips?.length
  const made = /^(.*) \+ \d+ more$/.exec(info.name)
  const first = info.clips?.[0]?.video.original_name
  if (!count || !made || !first || first.replace(/\.[^.]*$/, '') !== made[1]) return info.name
  return count > 1 ? `${made[1]} + ${count - 1} more` : made[1]
}

/** The Clips lane: the clips in the timeline's current order, named by their files. */
function clipLane(info: ProjectInfo, timeline: TimelineState): ClipLaneItem[] | undefined {
  if (!timeline.clips?.length) return undefined
  const files = [...(info.clips ?? []), ...(info.added_clips ?? [])]
  return timeline.clips.map((span) => ({
    ...span,
    name: files.find((c) => c.clip_id === span.clip_id)?.video.original_name ?? 'clip',
  }))
}

/**
 * The address the player loads. A multi-clip project's video is its clips joined in their
 * current order (F-62 phase 2), served at one address, so the order goes into it: a move, an
 * undo or a redo then loads the new video instead of the browser's cached one.
 */
function withClipOrder(url: string, timeline: TimelineState): string {
  if (!url || url.startsWith('blob:') || !timeline.clips?.length) return url
  const order = timeline.clips.map((c) => c.clip_id).join(',')
  let hash = 0
  for (let i = 0; i < order.length; i++) hash = (Math.imul(hash, 31) + order.charCodeAt(i)) | 0
  return `${url}${url.includes('?') ? '&' : '?'}order=${(hash >>> 0).toString(36)}`
}

/** A short key for the cuts and mutes in a timeline: it changes whenever they do. */
function editKey({ cuts, mutes }: TimelineState): string {
  const text = JSON.stringify([cuts, mutes])
  let hash = 0
  for (let i = 0; i < text.length; i++) hash = (Math.imul(hash, 31) + text.charCodeAt(i)) | 0
  return (hash >>> 0).toString(36)
}

export default App
