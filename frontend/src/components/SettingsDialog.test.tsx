import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../api'
import { createMockClient } from '../api/mock'
import type { CloudReply, SettingsReply } from '../api/types'
import { SettingsDialog } from './SettingsDialog'

const unset = { value: null, source: null }
const DEFAULTS = { face_threshold: 0.6, face_grow: 2.2, min_conf: 0.3, uncertain_below: 0.5 }

const reply = (over: Partial<SettingsReply> = {}): SettingsReply => ({
  planner: unset,
  planner_options: [
    { id: 'gemma4-e4b', label: 'Gemma 4 E4B (local)', provider: 'local', cloud: false },
    { id: 'opus-5-5', label: 'Claude Opus 5.5', provider: 'anthropic', cloud: true },
    { id: 'haiku-5-5', label: 'Claude Haiku 5.5', provider: 'anthropic', cloud: true },
    { id: 'gpt-5.6-terra', label: 'GPT-5.6 Terra', provider: 'openai', cloud: true },
    { id: 'gemini-3.5-flash-lite', label: 'Gemini 3.5 Flash-Lite', provider: 'gemini', cloud: true },
  ],
  judge: unset,
  judge_options: [
    { id: 'claude-haiku-5-5', label: 'Claude Haiku 5.5', provider: 'anthropic', cloud: true },
    { id: 'gpt-5.6-terra', label: 'GPT-5.6 Terra', provider: 'openai', cloud: true },
    { id: 'qwen3.5:4b', label: 'qwen3.5:4b', provider: 'local', cloud: false },
  ],
  ollama_url: { value: 'http://localhost:11434', source: null },
  local_models_error: null,
  keys: {
    anthropic: { set: true, hint: '…ab12', source: 'settings' },
    openai: { set: false, hint: null, source: null },
    gemini: { set: false, hint: null, source: null },
  },
  model_backend: 'remote',
  vision: { values: DEFAULTS, defaults: DEFAULTS, detectors_from_env: false },
  ...over,
})

function api({
  settings = reply(),
  allowed = false,
  saveSettings = vi.fn<ApiClient['saveSettings']>(async () => settings),
  setCloud = vi.fn<ApiClient['setCloud']>(async (_id, on): Promise<CloudReply> => ({
    allowed: on,
    allowed_at: on ? '2026-12-02T12:00:00Z' : null,
  })),
}: {
  settings?: SettingsReply
  allowed?: boolean
  saveSettings?: ApiClient['saveSettings']
  setCloud?: ApiClient['setCloud']
} = {}): ApiClient {
  return {
    ...createMockClient({ delayMs: 0 }),
    getSettings: async () => settings,
    saveSettings,
    getCloud: async () => ({ allowed, allowed_at: allowed ? '2026-12-02T12:00:00Z' : null }),
    setCloud,
  }
}

const group = (name: string) => within(screen.getByRole('group', { name }))

describe('SettingsDialog', () => {
  it('shows what is chosen and whether keys are set, never a key', async () => {
    render(<SettingsDialog api={api()} projectId="p1" onClose={() => {}} />)
    expect(await screen.findByText('Saved, ending …ab12')).toBeInTheDocument()
    expect(screen.getAllByText('Not set')).toHaveLength(2)
    expect(group('Planner provider').getByRole('button', { name: 'Commands only' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('keeps cloud models and keys locked until the project allows them', async () => {
    const setCloud = vi.fn<ApiClient['setCloud']>(async () => ({
      allowed: true,
      allowed_at: '2026-12-02T12:00:00Z',
    }))
    render(<SettingsDialog api={api({ setCloud })} projectId="p1" onClose={() => {}} />)
    const consent = await screen.findByRole('checkbox', { name: /Allow cloud models in this project/ })
    await waitFor(() => expect(consent).toBeEnabled())
    expect(consent).not.toBeChecked()
    expect(group('Planner provider').getByRole('button', { name: 'Claude' })).toBeDisabled()
    expect(group('Planner provider').getByRole('button', { name: 'Local' })).toBeEnabled()
    expect(screen.getByLabelText(/OpenAI API key/)).toBeDisabled()

    fireEvent.click(consent)

    await waitFor(() => expect(consent).toBeChecked())
    expect(setCloud).toHaveBeenCalledWith('p1', true)
    expect(group('Planner provider').getByRole('button', { name: 'Claude' })).toBeEnabled()
    expect(screen.getByLabelText(/OpenAI API key/)).toBeEnabled()
  })

  it('without a project, cloud models and keys stay locked and it says why', async () => {
    render(<SettingsDialog api={api()} projectId={null} onClose={() => {}} />)
    expect(await screen.findByText(/Open a project to allow them/)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(group('Planner provider').getByRole('button', { name: 'Gemini' })).toBeDisabled()
    expect(screen.getByLabelText(/Anthropic API key/)).toBeDisabled()
  })

  it('lists only the chosen provider’s models and sends the choice, keeping keys', async () => {
    const saveSettings = vi.fn<ApiClient['saveSettings']>(async () =>
      reply({ planner: { value: 'haiku-5-5', source: 'settings' } }),
    )
    render(<SettingsDialog api={api({ allowed: true, saveSettings })} projectId="p1" onClose={() => {}} />)
    await screen.findByRole('checkbox', { checked: true })
    fireEvent.click(group('Planner provider').getByRole('button', { name: 'Claude' }))
    const select = screen.getByLabelText('Planner model') as HTMLSelectElement
    expect([...select.options].map((o) => o.value)).toEqual(['opus-5-5', 'haiku-5-5'])
    fireEvent.change(select, { target: { value: 'haiku-5-5' } })
    fireEvent.change(screen.getByLabelText(/OpenAI API key/), { target: { value: 'sk-new' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(saveSettings).toHaveBeenCalledTimes(1))
    expect(saveSettings.mock.calls[0][0]).toEqual({
      planner: 'haiku-5-5',
      judge: null,
      ollama_url: 'http://localhost:11434',
      keys: { openai: 'sk-new' }, // the empty Anthropic field keeps the saved key
    })
    expect(await screen.findByRole('status')).toHaveTextContent('Saved')
  })

  it('removes a saved key only when asked', async () => {
    const saveSettings = vi.fn<ApiClient['saveSettings']>(async () => reply())
    render(<SettingsDialog api={api({ saveSettings })} projectId="p1" onClose={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(screen.getByText('Removed when you save.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(saveSettings).toHaveBeenCalled())
    expect(saveSettings.mock.calls[0][0].keys).toEqual({ anthropic: '' })
  })

  it('shows what the environment sets as read-only, and sends it back unchanged', async () => {
    const settings = reply({
      planner: { value: 'gemma4-e4b', source: 'environment' },
      keys: {
        anthropic: { set: true, hint: '…zz99', source: 'environment' },
        openai: { set: false, hint: null, source: null },
        gemini: { set: false, hint: null, source: null },
      },
    })
    const saveSettings = vi.fn<ApiClient['saveSettings']>(async () => settings)
    render(
      <SettingsDialog
        api={api({ settings, allowed: true, saveSettings })}
        projectId="p1"
        onClose={() => {}}
      />,
    )
    expect(await screen.findByText(/VIBE_PLANNER_LLM/)).toBeInTheDocument()
    expect(group('Planner provider').getByRole('button', { name: 'Local' })).toBeDisabled()
    expect(screen.getByLabelText(/Anthropic API key/)).toBeDisabled()
    expect(screen.getByText('From the server’s .env, ending …zz99')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(saveSettings).toHaveBeenCalled())
    expect(saveSettings.mock.calls[0][0].planner).toBe('gemma4-e4b')
  })

  it('shows the server’s reason when it refuses a choice', async () => {
    const saveSettings = vi.fn(async () => {
      throw new Error('planner: the planner is Claude Opus 5.5, which needs an API key for Anthropic')
    })
    render(<SettingsDialog api={api({ saveSettings })} projectId="p1" onClose={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('needs an API key for Anthropic')
  })

  it('closes on Escape', async () => {
    const onClose = vi.fn()
    render(<SettingsDialog api={api()} projectId="p1" onClose={onClose} />)
    await screen.findByText('Saved, ending …ab12')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalled()
  })
  describe('vision thresholds', () => {
    const faceBox = () => screen.getByLabelText('Face box size') as HTMLInputElement

    it('asks before saving a threshold change, and Cancel saves nothing', async () => {
      const saveSettings = vi.fn<ApiClient['saveSettings']>(async () => reply())
      render(<SettingsDialog api={api({ saveSettings })} projectId="p1" onClose={() => {}} />)
      fireEvent.change(await screen.findByLabelText('Face box size'), { target: { value: '2.6' } })
      fireEvent.click(screen.getByRole('button', { name: 'Save' }))

      const confirm = await screen.findByRole('alertdialog', {
        name: 'Analyse again with the new thresholds?',
      })
      expect(confirm).toHaveTextContent('Face box size: 2.2 → 2.6')
      expect(confirm).toHaveTextContent('can take as long as the first analysis')
      expect(within(confirm).getByRole('button', { name: 'Cancel' })).toHaveFocus()
      fireEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))

      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
      expect(saveSettings).not.toHaveBeenCalled()
      expect(faceBox().value).toBe('2.6') // the typed value stays, to save or change
    })

    it('saves after the confirmation, sends defaults as null, and tells the app', async () => {
      const changed = reply({
        vision: { values: { ...DEFAULTS, face_grow: 1.6 }, defaults: DEFAULTS, detectors_from_env: false },
      })
      const saveSettings = vi.fn<ApiClient['saveSettings']>(async () => changed)
      const onVisionSaved = vi.fn()
      render(
        <SettingsDialog
          api={api({ saveSettings })}
          projectId="p1"
          onClose={() => {}}
          onVisionSaved={onVisionSaved}
        />,
      )
      fireEvent.change(await screen.findByLabelText('Face box size'), { target: { value: '1.6' } })
      fireEvent.click(screen.getByRole('button', { name: 'Save' }))
      const confirm = await screen.findByRole('alertdialog')
      // Smaller than the tested default: masks less, so it says so.
      expect(confirm).toHaveTextContent('Face box size masks less than the tested default')
      fireEvent.click(within(confirm).getByRole('button', { name: 'Save thresholds' }))

      await waitFor(() => expect(saveSettings).toHaveBeenCalledTimes(1))
      expect(saveSettings.mock.calls[0][0].vision).toEqual({
        face_grow: 1.6,
        face_threshold: null,
        min_conf: null,
        uncertain_below: null,
      })
      expect(await screen.findByRole('status')).toHaveTextContent('Analyse each video again')
      expect(onVisionSaved).toHaveBeenCalledTimes(1)
      expect(faceBox().value).toBe('1.6')
    })

    it('saves other settings without asking and without touching the thresholds', async () => {
      const saveSettings = vi.fn<ApiClient['saveSettings']>(async () => reply())
      const onVisionSaved = vi.fn()
      render(
        <SettingsDialog
          api={api({ saveSettings })}
          projectId="p1"
          onClose={() => {}}
          onVisionSaved={onVisionSaved}
        />,
      )
      fireEvent.change(await screen.findByLabelText(/Ollama server/), {
        target: { value: 'http://gpu:11434' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Save' }))

      await waitFor(() => expect(saveSettings).toHaveBeenCalledTimes(1))
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
      expect(saveSettings.mock.calls[0][0].vision).toBeUndefined()
      expect(onVisionSaved).not.toHaveBeenCalled()
    })

    it('refuses a value out of range', async () => {
      render(<SettingsDialog api={api()} projectId="p1" onClose={() => {}} />)
      fireEvent.change(await screen.findByLabelText('Face box size'), { target: { value: '9' } })
      expect(screen.getByText('Between 1 and 4.')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    })

    it('Escape closes the confirmation first, then Settings', async () => {
      const onClose = vi.fn()
      render(<SettingsDialog api={api()} projectId="p1" onClose={onClose} />)
      fireEvent.change(await screen.findByLabelText('Uncertain below'), { target: { value: '0.7' } })
      fireEvent.click(screen.getByRole('button', { name: 'Save' }))
      await screen.findByRole('alertdialog')

      fireEvent.keyDown(document, { key: 'Escape' })
      await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
      expect(onClose).not.toHaveBeenCalled()
      fireEvent.keyDown(document, { key: 'Escape' })
      expect(onClose).toHaveBeenCalled()
    })

    it('locks the face settings when the server’s .env picks the detectors', async () => {
      render(
        <SettingsDialog
          api={api({
            settings: reply({ vision: { values: DEFAULTS, defaults: DEFAULTS, detectors_from_env: true } }),
          })}
          projectId="p1"
          onClose={() => {}}
        />,
      )
      expect(await screen.findByLabelText('Face box size')).toBeDisabled()
      expect(screen.getByLabelText('Person confidence threshold')).toBeEnabled()
    })
  })
})
