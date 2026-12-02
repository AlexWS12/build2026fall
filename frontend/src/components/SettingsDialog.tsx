import { useEffect, useId, useRef, useState, type Ref } from 'react'
import type { ApiClient } from '../api'
import type { CloudReply, KeyStatus, ModelOption, Setting, SettingsReply } from '../api/types'
import styles from './SettingsDialog.module.css'

type Provider = ModelOption['provider']
type CloudProvider = Exclude<Provider, 'local'>
type Choice = Provider | 'off'

const CLOUD: CloudProvider[] = ['anthropic', 'openai', 'gemini']

const CHOICE_LABEL: Record<Choice, string> = {
  off: 'Off',
  local: 'Local',
  anthropic: 'Claude',
  openai: 'OpenAI',
  gemini: 'Gemini',
}

const COMPANY: Record<CloudProvider, string> = {
  anthropic: 'Anthropic',
  openai: 'OpenAI',
  gemini: 'Google',
}

const KEY_FIELDS: {
  provider: CloudProvider
  label: string
  placeholder: string
}[] = [
  {
    provider: 'anthropic',
    label: 'Anthropic API key',
    placeholder: 'sk-ant-…',
  },
  { provider: 'openai', label: 'OpenAI API key', placeholder: 'sk-…' },
  {
    provider: 'gemini',
    label: 'Google (Gemini) API key',
    placeholder: 'AIza…',
  },
]

const isCloud = (choice: Choice): choice is CloudProvider => choice !== 'off' && choice !== 'local'

const choiceOf = (options: ModelOption[], id: string | null | undefined): Choice =>
  id ? (options.find((o) => o.id === id)?.provider ?? 'local') : 'off'

const fromEnv = (setting: Setting) => setting.source === 'environment'

type Keys = Record<CloudProvider, string>
const NO_KEYS: Keys = { anthropic: '', openai: '', gemini: '' }
const NOT_REMOVED: Record<CloudProvider, boolean> = {
  anthropic: false,
  openai: false,
  gemini: false,
}

/**
 * Which LLM plans the edits, which model judges descriptions ("the one with glasses"), the
 * Ollama server, and the cloud API keys (D-031). Cloud models are allowed per project (D-017):
 * until the open project allows them, cloud choices and key fields stay locked. Keys are
 * write-only: the server only says whether one is set and its last four characters. Anything
 * set in the server's .env wins and is shown read-only.
 */
export function SettingsDialog({
  api,
  projectId,
  onClose,
}: {
  api: ApiClient
  projectId: string | null
  onClose: () => void
}) {
  const titleId = useId()
  const [loaded, setLoaded] = useState<SettingsReply | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [cloud, setCloud] = useState<CloudReply | null>(null)
  const [cloudBusy, setCloudBusy] = useState(false)
  const [cloudError, setCloudError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const [plannerChoice, setPlannerChoice] = useState<Choice>('off')
  const [planner, setPlanner] = useState<string | null>(null)
  const [judgeChoice, setJudgeChoice] = useState<Choice>('off')
  const [judge, setJudge] = useState<string | null>(null)
  const [ollamaUrl, setOllamaUrl] = useState('')
  const [keys, setKeys] = useState<Keys>(NO_KEYS)
  const [removed, setRemoved] = useState(NOT_REMOVED)
  const first = useRef<HTMLButtonElement>(null)
  const problem = useRef<HTMLParagraphElement>(null)

  useEffect(() => {
    if (saveError) problem.current?.scrollIntoView?.({ block: 'nearest' })
  }, [saveError])

  function fill(reply: SettingsReply) {
    setLoaded(reply)
    setPlannerChoice(choiceOf(reply.planner_options, reply.planner.value))
    setPlanner(reply.planner.value ?? null)
    setJudgeChoice(choiceOf(reply.judge_options, reply.judge.value))
    setJudge(reply.judge.value ?? null)
    setOllamaUrl(reply.ollama_url.value ?? '')
    setKeys(NO_KEYS)
    setRemoved(NOT_REMOVED)
  }

  useEffect(() => {
    let active = true
    const message = (error: unknown) => (error instanceof Error ? error.message : String(error))
    api.getSettings().then(
      (reply) => active && fill(reply),
      (error: unknown) => active && setLoadError(message(error)),
    )
    if (projectId) {
      api.getCloud(projectId).then(
        (reply) => active && setCloud(reply),
        (error: unknown) => active && setCloudError(message(error)),
      )
    }
    return () => {
      active = false
    }
  }, [api, projectId])

  useEffect(() => {
    first.current?.focus()
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  const cloudAllowed = cloud?.allowed === true
  const touched = () => setSaved(false)

  async function toggleCloud(allowed: boolean) {
    if (!projectId) return
    setCloudBusy(true)
    setCloudError(null)
    try {
      setCloud(await api.setCloud(projectId, allowed))
    } catch (error) {
      setCloudError(error instanceof Error ? error.message : String(error))
    } finally {
      setCloudBusy(false)
    }
  }

  function pick(
    choice: Choice,
    options: ModelOption[],
    current: string | null,
    setChoice: (c: Choice) => void,
    setModel: (id: string | null) => void,
  ) {
    setChoice(choice)
    const mine = options.filter((o) => o.provider === choice)
    setModel(choice === 'off' ? null : (mine.find((o) => o.id === current)?.id ?? mine[0]?.id ?? null))
    touched()
  }

  async function save() {
    if (!loaded) return
    setSaving(true)
    setSaveError(null)
    setSaved(false)
    const keyChanges: Partial<Record<CloudProvider, string>> = {}
    for (const provider of CLOUD) {
      const typed = keys[provider].trim()
      if (typed) keyChanges[provider] = typed
      else if (removed[provider]) keyChanges[provider] = '' // an empty string removes it
    }
    try {
      const reply = await api.saveSettings({
        // A value from the environment is sent back as is: the server refuses any other.
        planner: fromEnv(loaded.planner) ? loaded.planner.value : plannerChoice === 'off' ? null : planner,
        judge: fromEnv(loaded.judge) ? loaded.judge.value : judgeChoice === 'off' ? null : judge,
        ollama_url: fromEnv(loaded.ollama_url) ? loaded.ollama_url.value : ollamaUrl.trim() || null,
        keys: keyChanges,
      })
      fill(reply)
      setSaved(true)
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : String(error))
    } finally {
      setSaving(false)
    }
  }

  const plannerOptions = (loaded?.planner_options ?? []).filter((o) => o.provider === plannerChoice)
  const judgeOptions = (loaded?.judge_options ?? []).filter((o) => o.provider === judgeChoice)
  const needs = new Set<CloudProvider>()
  if (isCloud(plannerChoice)) needs.add(plannerChoice)
  if (isCloud(judgeChoice)) needs.add(judgeChoice)
  // A cloud provider can be picked only once the project allows it; one already chosen stays
  // visible, so the page never hides what's saved.
  const lockedChoices = (current: Choice): Choice[] =>
    cloudAllowed ? [] : CLOUD.filter((p) => p !== current)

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
            <section className={styles.section} aria-label="Cloud models">
              <h3>Cloud models</h3>
              {projectId ? (
                <label className={styles.consent} data-on={cloudAllowed || undefined}>
                  <input
                    type="checkbox"
                    checked={cloudAllowed}
                    disabled={cloud === null || cloudBusy}
                    onChange={(e) => void toggleCloud(e.target.checked)}
                  />
                  <span>
                    <strong>Allow cloud models in this project.</strong> Your requests and the transcript go
                    to the planner's company, and crops of the people in this video to a cloud description
                    judge. Only allow it for footage whose people agreed to that (our data policy, D-017). Off
                    by default, and only for this project.
                  </span>
                </label>
              ) : (
                <p className={styles.note}>
                  Cloud models are allowed one project at a time. Open a project to allow them; until then you
                  can pick local models, and keys can't be added.
                </p>
              )}
              {cloudError && (
                <p className={styles.error} role="alert">
                  {cloudError}
                </p>
              )}
            </section>

            <section className={styles.section} aria-label="Planner">
              <h3>Planner</h3>
              <p className={styles.muted}>
                Turns what you type into edits when the built-in commands don't understand it. It only ever
                sees text.
              </p>
              <Segmented
                label="Planner provider"
                value={plannerChoice}
                choices={['off', 'local', 'anthropic', 'openai', 'gemini']}
                labels={{ ...CHOICE_LABEL, off: 'Commands only' }}
                disabled={fromEnv(loaded.planner)}
                locked={lockedChoices(choiceOf(loaded.planner_options, loaded.planner.value))}
                onChange={(c) => pick(c, loaded.planner_options, planner, setPlannerChoice, setPlanner)}
                firstRef={first}
              />
              {plannerChoice !== 'off' && (
                <ModelSelect
                  label="Planner model"
                  value={planner}
                  options={plannerOptions}
                  disabled={fromEnv(loaded.planner)}
                  onChange={(id) => {
                    setPlanner(id)
                    touched()
                  }}
                />
              )}
              <EnvNote setting={loaded.planner} variable="VIBE_PLANNER_LLM" />
              {isCloud(plannerChoice) && (
                <p className={styles.note}>
                  Requests and video metadata go to {COMPANY[plannerChoice]}, billed to your key. No frames
                  do.
                  {projectId &&
                    !cloudAllowed &&
                    ' This project hasn’t allowed cloud models, so it won’t be used here.'}
                </p>
              )}
            </section>

            <section className={styles.section} aria-label="Description judge">
              <h3>Description judge</h3>
              <p className={styles.muted}>
                Looks at crops of each person to answer requests like “the one with glasses”.
              </p>
              <Segmented
                label="Judge provider"
                value={judgeChoice}
                choices={['off', 'local', 'anthropic', 'openai']}
                labels={CHOICE_LABEL}
                disabled={fromEnv(loaded.judge)}
                locked={lockedChoices(choiceOf(loaded.judge_options, loaded.judge.value))}
                onChange={(c) => pick(c, loaded.judge_options, judge, setJudgeChoice, setJudge)}
              />
              {judgeChoice !== 'off' && (
                <ModelSelect
                  label="Judge model"
                  value={judge}
                  options={judgeOptions}
                  disabled={fromEnv(loaded.judge)}
                  empty={
                    judgeChoice === 'local'
                      ? `No models listed${loaded.local_models_error ? `: ${loaded.local_models_error}` : ''}`
                      : undefined
                  }
                  onChange={(id) => {
                    setJudge(id)
                    touched()
                  }}
                />
              )}
              <EnvNote setting={loaded.judge} variable="VIBE_VLM_MODEL" />
              {judgeChoice !== 'off' && loaded.model_backend === 'stub' && (
                <p className={styles.note}>
                  The server runs with VIBE_BACKEND=stub, so descriptions use clothing colours and this judge
                  isn't asked.
                </p>
              )}
            </section>

            <section className={styles.section} aria-label="Keys and servers">
              <h3>Keys and servers</h3>
              {!cloudAllowed && (
                <p className={styles.muted}>
                  {projectId
                    ? 'Allow cloud models for this project to add a key.'
                    : 'Open a project and allow cloud models to add a key.'}
                </p>
              )}
              {KEY_FIELDS.map(({ provider, label, placeholder }) => (
                <KeyField
                  key={provider}
                  label={label}
                  placeholder={placeholder}
                  status={loaded.keys[provider]}
                  value={keys[provider]}
                  removed={removed[provider]}
                  needed={needs.has(provider)}
                  locked={!cloudAllowed}
                  onChange={(v) => {
                    setKeys((k) => ({ ...k, [provider]: v }))
                    touched()
                  }}
                  onRemove={() => {
                    setRemoved((r) => ({ ...r, [provider]: !r[provider] }))
                    touched()
                  }}
                />
              ))}
              <label className={styles.field}>
                <span>Ollama server</span>
                <input
                  value={ollamaUrl}
                  spellCheck={false}
                  disabled={fromEnv(loaded.ollama_url)}
                  onChange={(e) => {
                    setOllamaUrl(e.target.value)
                    touched()
                  }}
                />
                <small className={styles.muted}>
                  {fromEnv(loaded.ollama_url)
                    ? 'Set in the server’s .env (OLLAMA_HOST).'
                    : 'For local models, e.g. a tunnel to a GPU machine. Save to list its models.'}
                </small>
              </label>
              <p className={styles.muted}>
                Keys are saved on the server, in its data folder (never in git), and never sent back to this
                page.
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

function EnvNote({ setting, variable }: { setting: Setting; variable: string }) {
  if (!fromEnv(setting)) return null
  return <p className={styles.muted}>Set in the server’s .env ({variable}), so it can’t be changed here.</p>
}

function Segmented({
  label,
  value,
  choices,
  labels,
  disabled,
  locked,
  onChange,
  firstRef,
}: {
  label: string
  value: Choice
  choices: Choice[]
  labels: Record<Choice, string>
  disabled: boolean
  locked: Choice[]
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
          disabled={disabled || locked.includes(choice)}
          title={locked.includes(choice) ? 'Allow cloud models for this project first' : undefined}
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
  disabled,
  empty,
  onChange,
}: {
  label: string
  value: string | null
  options: ModelOption[]
  disabled: boolean
  empty?: string
  onChange: (id: string) => void
}) {
  if (options.length === 0) return <p className={styles.muted}>{empty ?? 'No models to pick.'}</p>
  return (
    <label className={styles.field}>
      <span>{label}</span>
      <select value={value ?? ''} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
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
  locked,
  onChange,
  onRemove,
}: {
  label: string
  placeholder: string
  status: KeyStatus
  value: string
  removed: boolean
  needed: boolean
  locked: boolean
  onChange: (value: string) => void
  onRemove: () => void
}) {
  const env = status.source === 'environment'
  const current = status.set
    ? env
      ? `From the server’s .env, ending ${status.hint}`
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
          placeholder={env ? 'Set in .env' : status.set ? 'Leave empty to keep it' : placeholder}
          value={value}
          disabled={locked || env}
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
