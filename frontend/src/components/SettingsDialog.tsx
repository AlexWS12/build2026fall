import { useEffect, useId, useRef, useState, type Ref } from 'react'
import type { ApiClient } from '../api'
import type {
  CloudReply,
  KeyStatus,
  ModelOption,
  Setting,
  SettingsReply,
  VisionNumbers,
  VisionReply,
} from '../api/types'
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

type VisionKey = keyof VisionNumbers
type VisionForm = Record<VisionKey, string>

/** The vision thresholds the page edits. `safer`: which way masks more, so a value past the
 * tested default that way is fine and one the other way gets a warning. */
const VISION_FIELDS: {
  key: VisionKey
  label: string
  hint: string
  min: number
  max: number
  step: number
  face: boolean
  safer: 'lower' | 'higher'
}[] = [
  {
    key: 'face_grow',
    label: 'Face box size',
    hint: 'How much each face box is enlarged around its centre to cover the head. 1 is YuNet’s own box, eyes to mouth.',
    min: 1,
    max: 4,
    step: 0.1,
    face: true,
    safer: 'higher',
  },
  {
    key: 'face_threshold',
    label: 'Face confidence threshold',
    hint: 'Faces scoring below this are dropped. Lower finds more faces, and more false ones.',
    min: 0.05,
    max: 0.95,
    step: 0.05,
    face: true,
    safer: 'lower',
  },
  {
    key: 'min_conf',
    label: 'Person confidence threshold',
    hint: 'People and objects scoring below this are dropped.',
    min: 0,
    max: 1,
    step: 0.05,
    face: false,
    safer: 'lower',
  },
  {
    key: 'uncertain_below',
    label: 'Uncertain below',
    hint: 'Boxes scoring under this are kept but marked uncertain: padded more and listed for review.',
    min: 0,
    max: 1,
    step: 0.05,
    face: false,
    safer: 'higher',
  },
]

const round2 = (n: number) => Math.round(n * 100) / 100
const formOf = (numbers: VisionNumbers): VisionForm => ({
  face_threshold: String(numbers.face_threshold),
  face_grow: String(numbers.face_grow),
  min_conf: String(numbers.min_conf),
  uncertain_below: String(numbers.uncertain_below),
})

/** The typed value, rounded like the server rounds it, or null when it isn't a number in range. */
function parsed(form: VisionForm, field: (typeof VISION_FIELDS)[number]): number | null {
  const text = form[field.key].trim()
  const n = Number(text)
  if (text === '' || !Number.isFinite(n) || n < field.min || n > field.max) return null
  return round2(n)
}

/** What a vision change would do: which fields moved, which mask less than the tested
 * defaults, and whether any typed value is unusable. */
function visionChanges(form: VisionForm, vision: VisionReply) {
  const changed: { label: string; from: number; to: number }[] = []
  const riskier: string[] = []
  let invalid = false
  for (const field of VISION_FIELDS) {
    if (field.face && vision.detectors_from_env) continue
    const value = parsed(form, field)
    if (value === null) {
      invalid = true
      continue
    }
    const from = vision.values[field.key]
    if (value !== round2(from)) changed.push({ label: field.label, from, to: value })
    const fallback = vision.defaults[field.key]
    if (field.safer === 'lower' ? value > fallback : value < fallback) riskier.push(field.label)
  }
  return { changed, riskier, invalid }
}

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
 * Ollama server, the cloud API keys (D-031), and the vision thresholds. Changing a threshold
 * asks first, since every video has to be analysed again to use it. Cloud models are allowed
 * per project (D-017): until the open project allows them, cloud choices and key fields stay
 * locked. Keys are write-only: the server only says whether one is set and its last four
 * characters. Anything set in the server's .env wins and is shown read-only.
 */
export function SettingsDialog({
  api,
  projectId,
  onClose,
  onVisionSaved,
}: {
  api: ApiClient
  projectId: string | null
  onClose: () => void
  /** The vision thresholds changed: the open project's analysis may now be out of date. */
  onVisionSaved?: () => void
}) {
  const titleId = useId()
  const [loaded, setLoaded] = useState<SettingsReply | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [cloud, setCloud] = useState<CloudReply | null>(null)
  const [cloudBusy, setCloudBusy] = useState(false)
  const [cloudError, setCloudError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [vision, setVision] = useState<VisionForm | null>(null)
  const [confirming, setConfirming] = useState(false)
  const confirmingRef = useRef(false)
  useEffect(() => {
    confirmingRef.current = confirming
  }, [confirming])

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
    setVision(formOf(reply.vision.values))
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
    // Escape backs out of the confirmation first, then closes Settings.
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (confirmingRef.current) setConfirming(false)
      else onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  const cloudAllowed = cloud?.allowed === true
  const touched = () => setSaved(null)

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

  const changes = loaded && vision ? visionChanges(vision, loaded.vision) : null

  async function save() {
    if (!loaded || !vision) return
    setConfirming(false)
    setSaving(true)
    setSaveError(null)
    setSaved(null)
    const visionChanged = (changes?.changed.length ?? 0) > 0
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
        // Only when changed: any other save leaves the thresholds (and the analyses) alone.
        vision: visionChanged ? visionUpdate(vision, loaded.vision) : undefined,
      })
      fill(reply)
      setSaved(
        visionChanged
          ? 'Saved. Analyse each video again to use the new thresholds.'
          : 'Saved. The next request uses it.',
      )
      if (visionChanged) onVisionSaved?.()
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
              if (changes?.invalid) return
              // A threshold change means analysing again: say so before saving it.
              if (changes && changes.changed.length > 0) setConfirming(true)
              else void save()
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

            {vision && (
              <section className={styles.section} aria-label="Detection">
                <div className={styles.sectionHead}>
                  <h3>Detection</h3>
                  <button
                    type="button"
                    className={styles.link}
                    onClick={() => {
                      setVision(formOf(loaded.vision.defaults))
                      touched()
                    }}
                  >
                    Reset to defaults
                  </button>
                </div>
                <p className={styles.muted}>
                  How faces and people are found when a video is analysed. The defaults left no face exposed
                  on the tested clips; changing them means analysing each video again.
                </p>
                <div className={styles.grid}>
                  {VISION_FIELDS.map((field) => (
                    <VisionField
                      key={field.key}
                      field={field}
                      value={vision[field.key]}
                      fallback={loaded.vision.defaults[field.key]}
                      locked={field.face && loaded.vision.detectors_from_env}
                      onChange={(value) => {
                        setVision((v) => v && { ...v, [field.key]: value })
                        touched()
                      }}
                    />
                  ))}
                </div>
                {loaded.vision.detectors_from_env && (
                  <p className={styles.muted}>
                    The server’s .env picks the detectors (VIBE_VISION_DETECTORS), so the face settings don’t
                    apply. The person settings still do.
                  </p>
                )}
              </section>
            )}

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
                  {saved}
                </span>
              )}
              <button type="button" className={styles.secondary} onClick={onClose}>
                Close
              </button>
              <button type="submit" className={styles.primary} disabled={saving || changes?.invalid}>
                {saving ? 'Checking…' : 'Save'}
              </button>
            </footer>
          </form>
        )}
        {confirming && changes && (
          <ConfirmReanalysis
            changed={changes.changed}
            riskier={changes.riskier}
            onCancel={() => setConfirming(false)}
            onConfirm={() => void save()}
          />
        )}
      </div>
    </div>
  )
}

/** The body's `vision`: a value at its default is sent as null, so it follows the default. */
function visionUpdate(form: VisionForm, vision: VisionReply): Record<VisionKey, number | null> {
  const out = {} as Record<VisionKey, number | null>
  for (const field of VISION_FIELDS) {
    const value = parsed(form, field) ?? vision.values[field.key]
    out[field.key] = value === round2(vision.defaults[field.key]) ? null : value
  }
  return out
}

function VisionField({
  field,
  value,
  fallback,
  locked,
  onChange,
}: {
  field: (typeof VISION_FIELDS)[number]
  value: string
  fallback: number
  locked: boolean
  onChange: (value: string) => void
}) {
  const id = useId()
  const bad = !locked && parsed({ [field.key]: value } as VisionForm, field) === null
  return (
    <div className={styles.field}>
      <label htmlFor={id} className={styles.fieldLabel}>
        {field.label}
      </label>
      <input
        id={id}
        type="number"
        inputMode="decimal"
        min={field.min}
        max={field.max}
        step={field.step}
        value={value}
        disabled={locked}
        aria-invalid={bad || undefined}
        aria-describedby={`${id}-hint`}
        onChange={(e) => onChange(e.target.value)}
      />
      <small id={`${id}-hint`} className={bad ? styles.warn : styles.muted}>
        {bad ? `Between ${field.min} and ${field.max}.` : `${field.hint} Default ${fallback}.`}
      </small>
    </div>
  )
}

function ConfirmReanalysis({
  changed,
  riskier,
  onCancel,
  onConfirm,
}: {
  changed: { label: string; from: number; to: number }[]
  riskier: string[]
  onCancel: () => void
  onConfirm: () => void
}) {
  const titleId = useId()
  const bodyId = useId()
  const cancel = useRef<HTMLButtonElement>(null)
  useEffect(() => cancel.current?.focus(), [])
  return (
    <div className={styles.confirmBackdrop}>
      <div
        className={styles.confirm}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={bodyId}
      >
        <h3 id={titleId}>Analyse again with the new thresholds?</h3>
        <div id={bodyId}>
          <ul className={styles.changes}>
            {changed.map((c) => (
              <li key={c.label}>
                {c.label}: {c.from} → <strong>{c.to}</strong>
              </li>
            ))}
          </ul>
          <p>
            Saving doesn’t move any boxes yet. Each video keeps the boxes it was analysed with until you
            analyse it again (<strong>Analyse again</strong> in the header). That runs detection over the
            whole video and can take as long as the first analysis.
          </p>
          {riskier.length > 0 && (
            <p className={styles.risk}>
              {riskier.join(' and ')} {riskier.length === 1 ? 'masks' : 'mask'} less than the tested default,
              so faces or people may be left exposed. Check the review queue after analysing again.
            </p>
          )}
        </div>
        <div className={styles.confirmFoot}>
          <button ref={cancel} type="button" className={styles.secondary} onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className={styles.primary} onClick={onConfirm}>
            Save thresholds
          </button>
        </div>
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
