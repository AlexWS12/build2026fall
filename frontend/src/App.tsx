import { useEffect, useMemo, useRef, useState } from 'react'
import { defaultClient, type ApiClient } from './api'
import type { ProjectInfo } from './api/types'
import styles from './App.module.css'
import { ChatPanel } from './components/ChatPanel'
import { Landing } from './components/Landing'
import { Logo } from './components/Logo'
import { Player, type PlayerHandle } from './components/Player'
import { ReviewPanel } from './components/ReviewPanel'
import { SettingsDialog } from './components/SettingsDialog'
import { StatusBadge } from './components/StatusBadge'
import { formatTime } from './components/timeline'
import { TimelineView } from './components/TimelineView'
import { Toolbar } from './components/Toolbar'
import { TranscriptPanel } from './components/TranscriptPanel'
import {
  busyLabel,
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
      title="Settings: models and API keys"
      onClick={() => setSettingsOpen(true)}
    >
      <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="3" />
        <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
      </svg>
    </button>
  )
  const settings = settingsOpen && <SettingsDialog api={api} onClose={() => setSettingsOpen(false)} />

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
        />
        {settings}
      </>
    )
  }

  const { videoUrl } = project
  const measuredDuration = measured && measured.url === videoUrl ? measured.seconds : null
  const time = position && position.url === videoUrl ? position.seconds : 0
  const { video, info } = project.detail
  const duration = video.duration || measuredDuration
  const activity = session.status === 'open' ? busyLabel(session) : null
  const targets = project.tracks.length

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
        <strong className={styles.name}>{info.name}</strong>
        {video.duration > 0 && (
          <span className={styles.meta}>
            {formatTime(video.duration)} · {video.width}×{video.height}
          </span>
        )}
        <div className={styles.headerRight}>
          {error && (
            <span className={styles.error} role="alert">
              {error}
            </span>
          )}
          <StatusBadge api={api} />
          {project.analysed ? (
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
              Not analysed · Analyse video
            </button>
          )}
          <Toolbar
            canUndo={canUndo(session)}
            canRedo={canRedo(session)}
            canExport={canExport(session)}
            exporting={project.activity.kind === 'exporting'}
            exported={project.export}
            history={project.history}
            onUndo={commands.undo}
            onRedo={commands.redo}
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
          state={project.timeline}
          tracks={project.tracks}
          className={styles.player}
          handle={player}
          onTime={(seconds) => setPosition({ url: videoUrl, seconds })}
          onDuration={(seconds) => setMeasured({ url: videoUrl, seconds })}
        />
        <div className={styles.side}>
          <ChatPanel
            className={styles.chat}
            entries={project.chat}
            disabled={false}
            busy={canSend(session) ? null : (activity ?? opening)}
            undone={undone}
            focusedRequest={focusedRequest}
            onSend={commands.send}
            onFocusRequest={setFocusedRequest}
          />
          <ReviewPanel
            review={project.review}
            reviewError={project.reviewError}
            tracks={project.tracks}
            busy={!canSend(session)}
            onSeek={(seconds) => player.current?.seek(seconds)}
            onReview={commands.review}
          />
          <TranscriptPanel
            transcript={project.transcript}
            // The server holds the project busy while Whisper runs, like any other activity.
            disabled={!canSend(session)}
            busy={project.activity.kind === 'transcribing'}
            error={null}
            onTranscribe={commands.transcribe}
          />
        </div>
        <TimelineView
          state={project.timeline}
          duration={duration ?? null}
          tracks={project.tracks}
          time={time}
          focusedRequest={focusedRequest}
          className={styles.timeline}
          onSeek={(seconds) => player.current?.seek(seconds)}
          onFocusRequest={setFocusedRequest}
        />
      </main>
    </div>
  )
}

export default App
