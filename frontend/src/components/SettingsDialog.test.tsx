import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../api'
import { createMockClient } from '../api/mock'
import type { SettingsReply } from '../api/types'
import { SettingsDialog } from './SettingsDialog'

const reply = (over: Partial<SettingsReply> = {}): SettingsReply => ({
  planner: null,
  planner_options: [
    { id: 'opus-5-5', label: 'Claude Opus 5.5', provider: 'anthropic' },
    { id: 'haiku-5-5', label: 'Claude Haiku 5.5', provider: 'anthropic' },
    { id: 'gpt-5.6-terra', label: 'GPT-5.6 Terra', provider: 'openai' },
    { id: 'gemma3-12b', label: 'gemma3-12b', provider: 'local' },
  ],
  judge: null,
  judge_options: [
    { id: 'claude-opus-5-5', label: 'Claude Opus 5.5', provider: 'anthropic' },
    { id: 'gpt-5.6-terra', label: 'GPT-5.6 Terra', provider: 'openai' },
    { id: 'gemma3:12b', label: 'gemma3:12b', provider: 'local' },
  ],
  judge_cloud_ok: false,
  ollama_url: 'http://localhost:11434',
  local_models_error: null,
  anthropic_key: { set: true, hint: '…ab12', source: 'settings' },
  openai_key: { set: false, hint: null, source: null },
  model_backend: 'remote',
  ...over,
})

function api(saveSettings = vi.fn<ApiClient['saveSettings']>(async () => reply())): ApiClient {
  return { ...createMockClient({ delayMs: 0 }), getSettings: async () => reply(), saveSettings }
}

describe('SettingsDialog', () => {
  it('shows what is chosen and whether keys are set, never a key', async () => {
    render(<SettingsDialog api={api()} onClose={() => {}} />)
    expect(await screen.findByText('Saved, ending …ab12')).toBeInTheDocument()
    expect(screen.getByText('Not set')).toBeInTheDocument()
    const planner = within(screen.getByRole('group', { name: 'Planner provider' }))
    expect(planner.getByRole('button', { name: 'Templates only' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('lists only the chosen provider’s models and sends the choice, keeping keys', async () => {
    const save = vi.fn<ApiClient['saveSettings']>(async () => reply({ planner: 'haiku-5-5' }))
    render(<SettingsDialog api={api(save)} onClose={() => {}} />)
    const planner = within(await screen.findByRole('group', { name: 'Planner provider' }))
    fireEvent.click(planner.getByRole('button', { name: 'Claude' }))
    const select = screen.getByLabelText('Planner model') as HTMLSelectElement
    expect([...select.options].map((o) => o.value)).toEqual(['opus-5-5', 'haiku-5-5'])
    fireEvent.change(select, { target: { value: 'haiku-5-5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1))
    expect(save.mock.calls[0][0]).toMatchObject({
      planner: 'haiku-5-5',
      judge: null,
      anthropic_key: null, // empty field: keep the saved key
      openai_key: null,
    })
    expect(await screen.findByRole('status')).toHaveTextContent('Saved')
  })

  it('asks for consent before a cloud judge sees crops, and sends it', async () => {
    const save = vi.fn<ApiClient['saveSettings']>(async () => reply())
    render(<SettingsDialog api={api(save)} onClose={() => {}} />)
    const judge = within(await screen.findByRole('group', { name: 'Judge provider' }))
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    fireEvent.click(judge.getByRole('button', { name: 'OpenAI' }))
    const consent = screen.getByRole('checkbox')
    expect(consent.closest('label')).toHaveTextContent('Send crops of the people in my videos to OpenAI')
    fireEvent.click(consent)
    fireEvent.change(screen.getByLabelText(/OpenAI API key/), { target: { value: 'sk-new' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    expect(save.mock.calls[0][0]).toMatchObject({
      judge: 'gpt-5.6-terra',
      judge_cloud_ok: true,
      openai_key: 'sk-new',
    })
  })

  it('removes a saved key only when asked', async () => {
    const save = vi.fn<ApiClient['saveSettings']>(async () => reply())
    render(<SettingsDialog api={api(save)} onClose={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(screen.getByText('Removed when you save.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    expect(save.mock.calls[0][0].anthropic_key).toBe('')
  })

  it('shows the server’s reason when it refuses a choice', async () => {
    const save = vi.fn(async () => {
      throw new Error('planner: needs ANTHROPIC_API_KEY')
    })
    render(<SettingsDialog api={api(save)} onClose={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('planner: needs ANTHROPIC_API_KEY')
  })

  it('closes on Escape', async () => {
    const onClose = vi.fn()
    render(<SettingsDialog api={api()} onClose={onClose} />)
    await screen.findByText('Saved, ending …ab12')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalled()
  })
})
