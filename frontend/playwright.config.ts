import { defineConfig, devices } from '@playwright/test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

// Golden scenarios against the real app: the API and the built dashboard,
// on fresh SQLite databases. Two servers: the synthetic tenant and a fresh
// install with zero connectors.
//
//   npm run build && npx playwright test
//
// E2E_PYTHON points at the Python that has muster installed
// (default: python). The servers run from the repository root.

const python = process.env.E2E_PYTHON ?? 'python'
const root = path.resolve(import.meta.dirname, '..')
const stamp = Date.now()
const tempDbFiles: string[] = []
const db = (name: string) => {
  const file = path.join(os.tmpdir(), `bw-e2e-${name}-${stamp}.db`)
  tempDbFiles.push(file)
  return `sqlite+pysqlite:///${file.replace(/\\/g, '/')}`
}

process.on('exit', () => {
  for (const file of tempDbFiles) {
    for (const suffix of ['', '-wal', '-shm']) {
      try {
        fs.rmSync(`${file}${suffix}`, { force: true })
      } catch {
        // Ignore cleanup races if a file is already removed or briefly locked.
      }
    }
  }
})

const common = {
  MUSTER_ENV: 'dev',
  MUSTER_ALLOW_OPEN_API: 'true',
  MUSTER_SESSION_COOKIE_SECURE: 'false',
  MUSTER_SCHEDULER_ENABLED: 'false',
  MUSTER_RUN_ON_STARTUP: 'true',
  MUSTER_FRONTEND_DIR: 'frontend/dist',
  MUSTER_LOG_FORMAT: 'json',
}

const server = (port: number, env: Record<string, string>) => ({
  command: `"${python}" -m uvicorn muster.main:app --port ${port}`,
  cwd: root,
  url: `http://127.0.0.1:${port}/readyz`,
  reuseExistingServer: false,
  timeout: 120_000,
  env: { ...common, ...env },
  stdout: 'ignore' as const,
  // Server logs in CI (JSON lines); quiet locally.
  stderr: (process.env.CI ? 'pipe' : 'ignore') as 'pipe' | 'ignore',
})

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    // A French browser: every date and time must still be English (STE).
    locale: 'fr-FR',
    timezoneId: 'Europe/Paris',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'synthetic',
      testIgnore: /zero-connectors/,
      use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:8765' },
    },
    {
      name: 'zero',
      testMatch: /zero-connectors/,
      use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:8766' },
    },
  ],
  webServer: [
    server(8765, {
      MUSTER_DATABASE_URL: db('synthetic'),
      MUSTER_CONNECTORS: 'demo_data',
      MUSTER_DEMO_DATA_LIFECYCLE: 'true',
      MUSTER_SYNTHETIC_HISTORY: 'true',
    }),
    server(8766, { MUSTER_DATABASE_URL: db('zero'), MUSTER_CONNECTORS: 'none' }),
  ],
})
