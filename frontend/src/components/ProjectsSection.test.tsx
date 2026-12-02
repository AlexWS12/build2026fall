import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, test, vi } from 'vitest'
import type { ProjectInfo } from '../api/types'
import { ProjectsSection } from './ProjectsSection'

function project(id: string, name: string, extra: Partial<ProjectInfo> = {}): ProjectInfo {
  return {
    storage_version: 1,
    project_id: id,
    name,
    created_at: new Date().toISOString(),
    video: { sha256: 'a'.repeat(64), ext: '.mp4', original_name: 'upload.mp4' },
    ...extra,
  }
}

function setup(projects = [project('prj_1', 'interview'), project('prj_2', 'street walk')]) {
  const onOpen = vi.fn()
  const onRename = vi.fn(async (_id: string, _name: string) => {})
  const onDelete = vi.fn(async (_id: string) => {})
  render(
    <ProjectsSection
      projects={projects}
      disabled={false}
      onOpen={onOpen}
      onRename={onRename}
      onDelete={onDelete}
    />,
  )
  return { onOpen, onRename, onDelete }
}

const openMenu = (name: string) =>
  fireEvent.click(screen.getByRole('button', { name: `Options for ${name}` }))

describe('ProjectsSection', () => {
  test('lists every project as a card that opens it', () => {
    const { onOpen } = setup()
    expect(screen.getByText('2 projects, newest first')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open street walk' }))
    expect(onOpen).toHaveBeenCalledWith('prj_2')
  })

  test('the three-dot menu offers open, rename and delete, and Escape closes it', () => {
    const { onOpen } = setup()
    openMenu('interview')
    const menu = screen.getByRole('menu')
    const items = within(menu).getAllByRole('menuitem')
    expect(items.map((item) => item.textContent)).toEqual(['Open', 'Rename', 'Delete'])
    expect(items[0]).toHaveFocus()
    fireEvent.keyDown(menu, { key: 'ArrowDown' })
    expect(items[1]).toHaveFocus()
    fireEvent.keyDown(menu, { key: 'Escape' })
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Options for interview' })).toHaveFocus()

    openMenu('interview')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Open' }))
    expect(onOpen).toHaveBeenCalledWith('prj_1')
  })

  test('rename edits the name in place; Enter saves it', async () => {
    const { onRename } = setup()
    openMenu('interview')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }))
    const input = screen.getByLabelText('Project name')
    fireEvent.change(input, { target: { value: '  Final interview ' } })
    fireEvent.submit(input.closest('form')!)
    await waitFor(() => expect(onRename).toHaveBeenCalledWith('prj_1', 'Final interview'))
    await waitFor(() => expect(screen.queryByLabelText('Project name')).not.toBeInTheDocument())
  })

  test('Escape cancels a rename; an unchanged name sends nothing', () => {
    const { onRename } = setup()
    openMenu('interview')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }))
    const input = screen.getByLabelText('Project name')
    fireEvent.change(input, { target: { value: 'something else' } })
    fireEvent.keyDown(input, { key: 'Escape' })
    fireEvent.blur(input)
    expect(screen.queryByLabelText('Project name')).not.toBeInTheDocument()
    expect(onRename).not.toHaveBeenCalled()
  })

  test('a failed rename says why and keeps the field open', async () => {
    const { onRename } = setup()
    onRename.mockRejectedValueOnce(new Error('this project is busy with another request'))
    openMenu('interview')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }))
    const input = screen.getByLabelText('Project name')
    fireEvent.change(input, { target: { value: 'new name' } })
    fireEvent.submit(input.closest('form')!)
    expect(await screen.findByRole('alert')).toHaveTextContent('busy with another request')
    expect(screen.getByLabelText('Project name')).toBeInTheDocument()
  })

  test('delete asks first, and Cancel keeps the project', async () => {
    const { onDelete } = setup()
    openMenu('street walk')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }))
    const dialog = screen.getByRole('alertdialog')
    expect(dialog).toHaveTextContent("Delete street walk? Its edits, chat and exports go too.")
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(onDelete).not.toHaveBeenCalled()

    openMenu('street walk')
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }))
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith('prj_2'))
  })

  test('a multi-clip project says how many clips it has', () => {
    const clip = { clip_id: 'c', start: 0, duration: 1, photo: false, video: { sha256: 'a'.repeat(64), ext: '.mp4', original_name: 'a.mp4' } }
    setup([project('prj_3', 'trip', { clips: [clip, clip, clip] } as Partial<ProjectInfo>)])
    expect(screen.getByText('3 clips')).toBeInTheDocument()
  })

  test('past six projects, the rest are behind "Show all", and search finds any of them', () => {
    setup(Array.from({ length: 8 }, (_, i) => project(`prj_${i}`, `clip ${i}`)))
    expect(screen.getAllByRole('button', { name: /^Open clip/ })).toHaveLength(6)
    fireEvent.click(screen.getByRole('button', { name: 'Show all 8' }))
    expect(screen.getAllByRole('button', { name: /^Open clip/ })).toHaveLength(8)
    fireEvent.change(screen.getByLabelText('Find a project'), { target: { value: 'clip 7' } })
    expect(screen.getAllByRole('button', { name: /^Open clip/ })).toHaveLength(1)
  })
})
