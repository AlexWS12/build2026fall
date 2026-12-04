import { useState } from 'react'
import type { Diarization, Transcript } from '../api/types'
import { Panel } from './Panel'
import { speakerOf } from './preview'
import styles from './TranscriptPanel.module.css'

/** "0:07.08": minutes, then seconds to the hundredth. Rounds first, so 59.997 is "1:00.00". */
const clock = (seconds: number) => {
  const cs = Math.round(seconds * 100)
  return `${Math.floor(cs / 6000)}:${((cs % 6000) / 100).toFixed(2).padStart(5, '0')}`
}

const WHAT_FOR = 'Lets you cut or mute by what\'s said: "cut where he says hello".'

/**
 * The video's transcript (F-31): made on request, then used by the agent for "where he says X".
 * Until there is one it is just a title bar with its button, so the chat keeps the room.
 */
export function TranscriptPanel({
  transcript,
  disabled,
  busy,
  error,
  captions,
  className,
  onTranscribe,
  speakers = null,
}: {
  transcript: Transcript | null
  /** True until there's a project, or while a chat request is running. */
  disabled: boolean
  busy: boolean
  error: string | null
  /** Subtitle file URLs (F-61), timed for the video as it exports now. */
  captions?: { srt: string; vtt: string } | null
  className?: string
  onTranscribe: () => void
  /** Who spoke when (F-32): each line is named by who talks most in it ("Speaker 2"), the
   * number "mute speaker 2" takes. */
  speakers?: Diarization | null
}) {
  const [collapsed, setCollapsed] = useState(false)
  const segments = transcript?.segments.length ?? 0
  const hasContent = busy || !!error || transcript !== null
  return (
    <Panel
      title="Transcript"
      className={className}
      badge={
        transcript && segments > 0 ? (
          <span className={styles.count}>
            {segments} {segments === 1 ? 'line' : 'lines'}
          </span>
        ) : null
      }
      collapsed={collapsed}
      onToggle={hasContent ? () => setCollapsed((c) => !c) : undefined}
      actions={
        <button
          type="button"
          className={styles.button}
          title={WHAT_FOR}
          disabled={disabled || busy}
          onClick={onTranscribe}
        >
          Transcribe
        </button>
      }
    >
      {hasContent ? (
        <>
      {busy && <p className={styles.hint}>Transcribing…</p>}
      {error && <p role="alert">{error}</p>}
      {transcript && transcript.segments.length === 0 && <p className={styles.hint}>No speech found.</p>}
      {transcript && transcript.segments.length > 0 && captions?.srt && captions.vtt && (
        <p
          className={styles.downloads}
          title="Subtitles for the video as it is now, after its cuts and mutes"
        >
          <a href={captions.srt} download>
            Download .srt
          </a>
          <a href={captions.vtt} download>
            Download .vtt
          </a>
        </p>
      )}
      {transcript && transcript.segments.length > 0 && (
        <ol className={styles.segments} aria-label="Transcript segments">
          {transcript.segments.map((segment, i) => {
            const speaker = speakerOf(speakers, segment.start, segment.end)
            return (
              <li key={i}>
                <span className={styles.time}>{clock(segment.start)}</span>{' '}
                {speaker && (
                  <>
                    <span className={styles.speaker}>Speaker {speaker.slice(1)}:</span>{' '}
                  </>
                )}
                {segment.text}
              </li>
            )
          })}
        </ol>
      )}
        </>
      ) : null}
    </Panel>
  )
}
