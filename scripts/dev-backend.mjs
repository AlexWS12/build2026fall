// `npm run dev:backend`: the backend with --reload, reading the repo's .env when there is one.
// `uv run --env-file` stops when the file is missing, so it's only passed when .env exists.
// Variables already set in the shell win over .env. Plain Node, so it runs the same on Windows.
// The port is VIBE_API_PORT from the shell (default 8000); the Vite proxy reads the same variable.
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('..', import.meta.url))
const envFile = fileURLToPath(new URL('../.env', import.meta.url))

const args = ['run', '--directory', 'backend']
if (existsSync(envFile)) args.push('--env-file', envFile)
const port = process.env.VIBE_API_PORT || '8000'
// Reload on source changes only. Watching all of backend/ includes .venv, so a `uv sync` or
// `uv run` while the server runs set off a reload storm that could stop the server.
const src = fileURLToPath(new URL('../backend/src', import.meta.url))
args.push('uvicorn', 'vibe.api.app:app', '--reload', '--reload-dir', src, '--port', port)
args.push(...process.argv.slice(2))

console.log(existsSync(envFile) ? 'backend: using .env' : 'backend: no .env, using defaults')
console.log(`backend: port ${port}`)
const child = spawn('uv', args, { cwd: root, stdio: 'inherit' })

for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal))
child.on('error', (err) => {
  console.error(`backend: could not start uv (${err.message}). Is uv installed?`)
  process.exit(1)
})
child.on('exit', (code, signal) => process.exit(code ?? (signal ? 1 : 0)))
