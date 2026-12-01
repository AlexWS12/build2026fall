import { useEffect, useId, useRef, useState, type Ref } from 'react'
import type { ApiClient } from '../api'
import type { KeyStatus, ModelOption, SettingsReply } from '../api/types'
import styles from './SettingsDialog.module.css'

type Provider = ModelOption['provider']
type Choice = Provider | 'off'

const PROVIDER_LABEL: Record<Choice, string> = {
  off: 'Off',
  anthropic: 'Claude',
  openai: 'OpenAI',
  local: 'Local (Ollama)',
}

const COMPANY: Record<Provider, string> = {
  anthropic: 'Anthropic',
  openai: 'OpenAI',
  local: 'your Ollama server',
}

const providerOf = (options: ModelOption[], id: string | null): Choice =>
  id === null ? 'off' : (options.find((o) => o.id === id)?.provider ?? 'local')

/**
 * Which LLM plans the edits, which model judges descriptions ("the one with glasses"), and the
 * keys they need. Keys are write-only: the server only says whether one is set and its last four
 * characters. The server checks a choice by building it, and refuses one that doesn't work.
 */
export function SettingsDialog({ api, onClose }: { api: ApiClient; onClose: () => void }) {
  const titleId = useId()
  const [loaded, setLoaded] = useState<SettingsReply | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const [plannerChoice, setPlannerChoice] = useState<Choice>('off')
  const [planner, setPlanner] = useState<string | null>(null)
  const [judgeChoice, setJudgeChoice] = useState<Choice>('off')
  const [judge, setJudge] = useState<string | null>(null)
  const [cloudOk, setCloudOk] = useState(false)
  const [ollamaUrl, setOllamaUrl] = useState('')
  const [anthropicKey, setAnthropicKey] = useState('')
  const [openaiKey, setOpenaiKey] = useState('')
  const [removed, setRemoved] = useState<{ anthropic: boolean; openai: boolean }>({
    anthropic: false,
    openai: false,
  })
  const first = useRef<HTMLButtonElement>(null)
  const problem = useRef<HTMLParagraphElement>(null)

  // The reason sits just above the buttons, often below the fold of a long form.
  useEffect(() => {
    if (saveError) problem.current?.scrollIntoView?.({ block: 'nearest' })
  }, [saveError])

  function fill(reply: SettingsReply) {
    setLoaded(reply)
    setPlannerChoice(providerOf(reply.planner_options, reply.planner ?? null))
    setPlanner(reply.planner ?? null)
    setJudgeChoice(providerOf(reply.judge_options, reply.judge ?? null))
    setJudge(reply.judge ?? null)
    setCloudOk(reply.judge_cloud_ok)
    setOllamaUrl(reply.ollama_url)
    setAnthropicKey('')
    setOpenaiKey('')
    setRemoved({ anthropic: false, openai: false })
  }

  useEffect(() => {
    let active = true
    api.getSettings().then(
      (reply) => active && fill(reply),
      (error: unknown) => active && setLoadError(error instanceof Error ? error.message : String(error)),
    )
    return () => {
      active = false
    }
  }, [api])

  useEffect(() => {
    first.current?.focus()
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  const plannerOptions = (loaded?.planner_options ?? []).filter((o) => o.provider === plannerChoice)
  const judgeOptions = (loaded?.judge_options ?? []).filter((o) => o.provider === judgeChoice)
  const judgeCloud = judgeChoice === 'anthropic' || judgeChoice === 'openai'
  const needs = new Set<Provider>()
  if (plannerChoice !== 'off' && plannerChoice !== 'local') needs.add(plannerChoice)
  if (judgeCloud) needs.add(judgeChoice)

  function pickPlanner(choice: Choice) {
    setPlannerChoice(choice)
    const options = (loaded?.planner_options ?? []).filter((o) => o.provider === choice)
    setPlanner(choice === 'off' ? null : (options.find((o) => o.id === planner)?.id ?? options[0]?.id ?? null))
    setSaved(false)
  }

  function pickJudge(choice: Choice) {
    setJudgeChoice(choice)
    const options = (loaded?.judge_options ?? []).filter((o) => o.provider === choice)
    setJudge(choice === 'off' ? null : (options.find((o) => o.id === judge)?.id ?? options[0]?.id ?? null))
    setSaved(false)
  }

  async function save() {
    setSaving(true)
    setSaveError(null)
    setSaved(false)
    try {
      const reply = await api.saveSettings({
        planner: plannerChoice === 'off' ? null : planner,
        judge: judgeChoice === 'off' ? null : judge,
        judge_cloud_ok: judgeCloud && cloudOk,
        ollama_url: ollamaUrl,
        // Null keeps the saved key; an empty string removes it.
        anthropic_key: anthropicKey.trim() || (removed.anthropic ? '' : null),
        openai_key: openaiKey.trim() || (removed.openai ? '' : null),
      })
      fill(reply)
      setSaved(true)
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : String(error))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className={styles.backdrop} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={styles.dialog} role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <header className={styles.head}>
          <h2 id={titleId}>Settings</h2>
          <button type="button" className={styles.close} aria-label="Close settings" onClick={onClose}>
            ×
          </button>
        </header>

        {loadError && (
          <p className={styles.error} role="alert">
            Couldn't load the settings: {loadError}
          </p>
        )}
        {!loaded && !loadError && <p className={styles.muted}>Loading…</p>}

        {loaded && (
          <form
            className={styles.body}
            onSubmit={(event) => {
              event.preventDefault()
              void save()
            }}
          >
            <section className={styles.section} aria-label="Planner">
              <h3>Planner</h3>
              <p className={styles.muted}>Turns what you type into edits. It only ever sees text.</p>
              <Segmented
                label="Planner provider"
                value={plannerChoice}
                choices={['off', 'anthropic', 'openai', 'local']}
                labels={{ ...PROVIDER_LABEL, off: 'Templates only' }}
                onChange={pickPlanner}
                firstRef={first}
              />
              {plannerChoice !== 'off' && (
                <ModelSelect
                  label="Planner model"
                  value={planner}
                  options={plannerOptions}
                  onChange={(id) => {
                    setPlanner(id)
                    setSaved(false)
                  }}
                />
              )}
              {plannerChoice === 'anthropic' || plannerChoice === 'openai' ? (
                <p className={styles.note}>
                  Your requests and the video's metadata go to {COMPANY[plannerChoice]}. No frames do.
                  It's billed to the key below.
                </p>
              ) : null}
            </section>

            <section className={styles.section} aria-label="Description judge">
              <h3>Description judge</h3>
              <p className={styles.muted}>
                Looks at crops of each person to answer requests like "the one with glasses".
              </p>
              <Segmented
                label="Judge provider"
                value={judgeChoice}
                choices={['off', 'anthropic', 'openai', 'local']}
                labels={PROVIDER_LABEL}
                onChange={pickJudge}
              />
              {judgeChoice !== 'off' && (
                <ModelSelect
                  label="Judge model"
                  value={judge}
                  options={judgeOptions}
                  empty={
                    judgeChoice === 'local'
                      ? `No models listed${loaded.local_models_error ? `: ${loaded.local_models_error}` : ''}`
                      : undefined
                  }
                  onChange={(id) => {
                    setJudge(id)
                    setSaved(false)
                  }}
                />
              )}
              {judgeCloud && (
                <label className={styles.consent}>
                  <input
                    type="checkbox"
                    checked={cloudOk}
                    onChange={(e) => {
                      setCloudOk(e.target.checked)
                      setSaved(false)
                    }}
                  />
                  <span>
                    Send crops of the people in my videos to {COMPANY[judgeChoice as Provider]}. Our
                    data policy (D-017) keeps them on this machine unless you allow it, so only tick
                    this for footage you may share.
                  </span>
                </label>
              )}
              {judgeChoice !== 'off' && loaded.model_backend === 'stub' && (
                <p className={styles.note}>
                  This server runs with VIBE_BACKEND=stub, so descriptions use clothing colours only
                  and this judge isn't asked.
                </p>
              )}
            </section>

            <section className={styles.section} aria-label="Keys and servers">
              <h3>Keys and servers</h3>
              <KeyField
                label="Anthropic API key"
                placeholder="sk-ant-…"
                status={loaded.anthropic_key}
                value={anthropicKey}
                removed={removed.anthropic}
                needed={needs.has('anthropic')}
                onChange={(v) => {
                  setAnthropicKey(v)
                  setSaved(false)
                }}
                onRemove={() => setRemoved((r) => ({ ...r, anthropic: !r.anthropic }))}
              />
              <KeyField
                label="OpenAI API key"
                placeholder="sk-…"
                status={loaded.openai_key}
                value={openaiKey}
                removed={removed.openai}
                needed={needs.has('openai')}
                onChange={(v) => {
                  setOpenaiKey(v)
                  setSaved(false)
                }}
                onRemove={() => setRemoved((r) => ({ ...r, openai: !r.openai }))}
              />
              <label className={styles.field}>
                <span>Ollama server</span>
                <input
                  value={ollamaUrl}
                  spellCheck={false}
                  onChange={(e) => {
                    setOllamaUrl(e.target.value)
                    setSaved(false)
                  }}
                />
                <small className={styles.muted}>
                  For local models, e.g. a tunnel to a GPU node. Save to list its models.
                </small>
              </label>
              <p className={styles.muted}>
                Keys are saved on the server, in its data folder (never in git), and are never sent
                back to this page.
              </p>
            </section>

            {saveError && (
              <p ref={problem} className={styles.error} role="alert">
                {saveError}
              </p>
            )}
            <footer className={styles.foot}>
              {saved && (
                <span className={styles.ok} role="status">
                  Saved. The next request uses it.
                </span>
              )}
              <button type="button" className={styles.secondary} onClick={onClose}>
                Close
              </button>
              <button type="submit" className={styles.primary} disabled={saving}>
                {saving ? 'Checking…' : 'Save'}
              </button>
            </footer>
          </form>
        )}
      </div>
    </div>
  )
}

function Segmented({
  label,
  value,
  choices,
  labels,
  onChange,
  firstRef,
}: {
  label: string
  value: Choice
  choices: Choice[]
  labels: Record<Choice, string>
  onChange: (choice: Choice) => void
  firstRef?: Ref<HTMLButtonElement>
}) {
  return (
    <div className={styles.segmented} role="group" aria-label={label}>
      {choices.map((choice, i) => (
        <button
          key={choice}
          ref={i === 0 ? firstRef : undefined}
          type="button"
          aria-pressed={value === choice}
          onClick={() => onChange(choice)}
        >
          {labels[choice]}
        </button>
      ))}
    </div>
  )
}

function ModelSelect({
  label,
  value,
  options,
  empty,
  onChange,
}: {
  label: string
  value: string | null
  options: ModelOption[]
  empty?: string
  onChange: (id: string) => void
}) {
  if (options.length === 0) return <p className={styles.muted}>{empty ?? 'No models to pick.'}</p>
  return (
    <label className={styles.field}>
      <span>{label}</span>
      <select value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  )
}

function KeyField({
  label,
  placeholder,
  status,
  value,
  removed,
  needed,
  onChange,
  onRemove,
}: {
  label: string
  placeholder: string
  status: KeyStatus
  value: string
  removed: boolean
  needed: boolean
  onChange: (value: string) => void
  onRemove: () => void
}) {
  const current = status.set
    ? status.source === 'environment'
      ? `From the environment (.env), ending ${status.hint}`
      : `Saved, ending ${status.hint}`
    : 'Not set'
  return (
    <label className={styles.field}>
      <span>
        {label}
        {needed && !status.set && !value && <em className={styles.needed}> needed for your choice</em>}
      </span>
      <span className={styles.keyRow}>
        <input
          type="password"
          autoComplete="off"
          spellCheck={false}
          placeholder={status.set ? 'Leave empty to keep it' : placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
        {status.set && status.source === 'settings' && (
          <button type="button" className={styles.secondary} onClick={onRemove}>
            {removed ? 'Keep' : 'Remove'}
          </button>
        )}
      </span>
      <small className={removed ? styles.warn : styles.muted}>
        {removed ? 'Removed when you save.' : current}
      </small>
    </label>
  )
}
