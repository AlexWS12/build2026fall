import { afterEach, expect, test, vi } from 'vitest'
import { SERVER_DOWN, httpClient } from './client'

afterEach(() => {
  vi.unstubAllGlobals()
})

test('a stopped backend reads as plain words, not a status line', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response('Bad Gateway', { status: 502 })))
  await expect(httpClient.getState('p1')).rejects.toThrow(SERVER_DOWN)
})

test('a refused connection reads the same way', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))))
  await expect(httpClient.health()).rejects.toThrow(SERVER_DOWN)
})

test("the server's own detail still wins", async () => {
  const body = JSON.stringify({ detail: 'this project is busy with another request' })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status: 409 })))
  await expect(httpClient.getState('p1')).rejects.toThrow('this project is busy')
})

test('nothing waiting for a go-ahead is a quiet 200 with null (bug F)', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response('null', { status: 200 })))
  await expect(httpClient.getPreview('p1')).resolves.toBeNull()
})

test('a 404 from the preview route means the project is gone, not "nothing waiting"', async () => {
  const body = JSON.stringify({ detail: 'no such project' })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status: 404 })))
  await expect(httpClient.getPreview('p1')).rejects.toThrow('no such project')
})

test('rename sends the new name with PATCH', async () => {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response('{}', { status: 200 }))
  vi.stubGlobal('fetch', fetch)

  await httpClient.renameProject('p1', 'Night walk')

  const [url, init] = fetch.mock.calls[0]
  expect(url).toBe('/api/projects/p1')
  expect(init?.method).toBe('PATCH')
  expect(JSON.parse(init?.body as string)).toEqual({ name: 'Night walk' })
})

test('delete is a DELETE, and its empty 204 reply is fine', async () => {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetch)

  await expect(httpClient.deleteProject('p1')).resolves.toBeUndefined()

  const [url, init] = fetch.mock.calls[0]
  expect(url).toBe('/api/projects/p1')
  expect(init?.method).toBe('DELETE')
})

test('several files go up as one request, one "file" part each, in order (F-62)', async () => {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response('{}', { status: 201 }))
  vi.stubGlobal('fetch', fetch)
  const files = ['b.mp4', 'a.mp4'].map((name) => new File(['x'], name))

  await httpClient.createProject(files)

  const body = fetch.mock.calls[0][1]?.body as FormData
  expect(body.getAll('file').map((f) => (f as File).name)).toEqual(['b.mp4', 'a.mp4'])
})

test('reordering sends the clip ids in the new order', async () => {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response('{}', { status: 200 }))
  vi.stubGlobal('fetch', fetch)

  await httpClient.reorderClips('p1', ['clip_b', 'clip_a'])

  const [url, init] = fetch.mock.calls[0]
  expect(url).toBe('/api/projects/p1/clips')
  expect(init?.method).toBe('PUT')
  expect(JSON.parse(init?.body as string)).toEqual({ order: ['clip_b', 'clip_a'] })
})

test('a video never diarized has no speakers: a 404 is null, not an error (F-32)', async () => {
  const body = JSON.stringify({ detail: 'no speaker turns for this video yet' })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status: 404 })))
  await expect(httpClient.getSpeakers('p1')).resolves.toBeNull()
})

test("speaker turns that can't be read are still an error (F-32)", async () => {
  const body = JSON.stringify({ detail: "this video's speaker turns can't be read" })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status: 503 })))
  await expect(httpClient.getSpeakers('p1')).rejects.toThrow("can't be read")
})

test('export asks for burned-in captions only when told to (F-61)', async () => {
  const reply = JSON.stringify({ name: 'export_1.mp4', url: '/x', duration: 1, issues: [] })
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(reply, { status: 200 }))
  vi.stubGlobal('fetch', fetch)

  await httpClient.exportVideo('p1')
  await httpClient.exportVideo('p1', true)

  expect(fetch.mock.calls.map(([url, init]) => [url, init?.method])).toEqual([
    ['/api/projects/p1/exports', 'POST'],
    ['/api/projects/p1/exports?captions=burn', 'POST'],
  ])
})
