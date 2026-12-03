#!/usr/bin/env node
// Local-only Antigravity Stop hook gate (0 CI/CD minutes).
// Runs when an agent finishes a turn after touching frontend/ files.
// Blocks turn completion (`decision: "continue"`) if design, CSS, or TS checks fail.

import { execFileSync, spawnSync } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const repoRoot = resolve(__dirname, '..', '..')

function emit(obj) {
  process.stdout.write(JSON.stringify(obj) + '\n')
  process.exit(0)
}

let payload = {}
try {
  const raw = readFileSync(0, 'utf8').trim()
  if (raw) payload = JSON.parse(raw)
} catch {
  emit({ decision: 'stop' })
}

// Only gate normal turn completion, and never loop if continuationActive is already true.
if (payload.terminationReason && payload.terminationReason !== 'NO_TOOL_CALL') {
  emit({ decision: 'stop' })
}
if (payload.continuationActive === true) {
  emit({ decision: 'stop' })
}

// Fast-exit (<15ms) if no files under frontend/ were modified or added.
let frontendTouched = false
try {
  const statusOut = execFileSync('git', ['status', '--porcelain', '--', 'frontend/'], {
    cwd: repoRoot,
    encoding: 'utf8',
    timeout: 5000,
  })
  frontendTouched = statusOut.trim().length > 0
} catch {
  emit({ decision: 'stop' })
}

if (!frontendTouched) {
  emit({ decision: 'stop' })
}

const failures = []

function runStep(label, cmd, args, cwd = repoRoot) {
  const res = spawnSync(cmd, args, {
    cwd,
    encoding: 'utf8',
    timeout: 20000,
    shell: process.platform === 'win32' && cmd === 'npm',
  })
  if (res.status !== 0) {
    const out = `${res.stdout || ''}\n${res.stderr || ''}`.trim()
    failures.push(`[${label}]\n${out || `Exited with status ${res.status}`}`)
  }
}

runStep('check-design', process.execPath, [join(repoRoot, '.agents', 'hooks', 'check-design.mjs')])

const checkCssPath = join(repoRoot, 'frontend', 'scripts', 'check-css.mjs')
if (existsSync(checkCssPath)) {
  runStep('check-css', process.execPath, [checkCssPath])
}

const nodeModulesPath = join(repoRoot, 'frontend', 'node_modules')
if (existsSync(nodeModulesPath)) {
  runStep('typecheck', 'npm', ['--prefix', 'frontend', 'run', 'typecheck'])
}

if (failures.length > 0) {
  emit({
    decision: 'continue',
    reason:
      'Local Design Governance gate failed on modified frontend/ files. Fix all errors below before finishing:\n\n' +
      failures.join('\n\n'),
  })
}

emit({ decision: 'stop' })
