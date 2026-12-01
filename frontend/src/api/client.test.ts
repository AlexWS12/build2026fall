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
