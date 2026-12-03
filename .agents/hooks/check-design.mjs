#!/usr/bin/env node
// Local-only deterministic Design Governance Linter (0 CI minutes).
// Enforces CSS class existence, cross-file selector uniqueness, approved UI SDK
// primitives, Glossary discipline, token-only styling, and banned inline styles.

import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const repoRoot = resolve(__dirname, '..', '..')
const frontendSrc = join(repoRoot, 'frontend', 'src')

if (!existsSync(frontendSrc)) {
  console.log('design governance check: skipped (no frontend/src directory)')
  process.exit(0)
}

const isCoreRepo = existsSync(join(frontendSrc, 'styles.css'))
const problems = []

function stripCssComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
}

function walkFiles(dir, ext, out = []) {
  if (!existsSync(dir)) return out
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) {
      walkFiles(full, ext, out)
    } else if (entry.name.endsWith(ext)) {
      out.push(full)
    }
  }
  return out
}

// Pre-existing structural/Playwright hook classes on master; no new unstyled classes allowed.
const BASELINE_STRUCTURAL_HOOKS = new Set([
  'sr-only',
  'table',
  'input',
  'meter',
  'banner',
  'people',
  'tool-cell',
  'ok-text',
  'bad-text',
  'mono-sm',
  'align-right',
  'clickable-row',
  'muted-row',
  'row-title',
  'cell-title',
  'search-clear',
  'empty-inline',
  'vendor-app',
  'incident-caveat',
  'panel-state',
  'users-table',
  'tokens-table',
  'chain-table',
  'pane-list',
  'pane-row',
  'pane-row-head',
  'stat-meta',
  'card-pad',
  'drawer-actions',
  'list-main',
  'rcp-issue',
  'check-toggle-inline',
])

const BASELINE_DUPLICATE_CLASSES = new Set([
  'styles/connectors.css|styles/layout.css|nav',
])

// 1. Collect CSS files and declared classes
const cssFiles = walkFiles(frontendSrc, '.css')
const declaredClasses = new Set()
const classOwners = new Map()

for (const cssPath of cssFiles) {
  const rel = relative(frontendSrc, cssPath).replaceAll('\\', '/')
  const raw = readFileSync(cssPath, 'utf8')
  const cleaned = stripCssComments(raw)

  for (const m of cleaned.matchAll(/\.([a-zA-Z_-][a-zA-Z0-9_-]*)/g)) {
    declaredClasses.add(m[1])
  }

  const lines = cleaned.split('\n')
  let depth = 0
  lines.forEach((line, idx) => {
    const trimmed = line.trim()
    if (depth === 0 && /^\.[a-zA-Z_-][a-zA-Z0-9_-]*\s*\{$/.test(trimmed)) {
      const cls = trimmed.slice(1, trimmed.indexOf('{')).trim()
      const prev = classOwners.get(cls)
      if (prev && prev.file !== rel) {
        const pairKey = [prev.file, rel].sort().join('|') + `|${cls}`
        if (!BASELINE_DUPLICATE_CLASSES.has(pairKey)) {
          problems.push(
            `${rel}:${idx + 1}: duplicate standalone class '.${cls}' (already defined in ${prev.file}:${prev.line})`,
          )
        }
      } else if (!prev) {
        classOwners.set(cls, { file: rel, line: idx + 1 })
      }
    }
    for (const ch of line) {
      if (ch === '{') depth += 1
      else if (ch === '}') depth = Math.max(0, depth - 1)
    }
  })

  // For commercial repo (which has no check-css.mjs), enforce token-only colors and no !important
  if (!isCoreRepo) {
    let inReducedMotion = false
    let rmDepth = 0
    lines.forEach((line, idx) => {
      if (!inReducedMotion && /@media[^{]*prefers-reduced-motion\s*:\s*reduce/.test(line)) {
        inReducedMotion = true
        rmDepth = 0
      }
      if (inReducedMotion) {
        for (const ch of line) {
          if (ch === '{') rmDepth += 1
          else if (ch === '}') {
            rmDepth -= 1
            if (rmDepth <= 0) {
              inReducedMotion = false
              break
            }
          }
        }
        return
      }
      if (/!important\b/.test(line)) {
        problems.push(`${rel}:${idx + 1}: avoid !important outside prefers-reduced-motion`)
      }
      if (/#[0-9a-fA-F]{3,8}\b|\b(rgba?|hsla?)\(/.test(line)) {
        problems.push(`${rel}:${idx + 1}: use semantic CSS tokens instead of hardcoded colors`)
      }
    })
  }
}

// 2. Scan all TSX files for banned primitives, static inline styles, Glossary leaks, and undefined CSS classes
const tsxFiles = walkFiles(frontendSrc, '.tsx')
const BANNED_LAYOUT_STYLE_KEYS = /\b(fontSize|fontWeight|padding|paddingTop|paddingBottom|paddingLeft|paddingRight|margin|marginTop|marginBottom|marginLeft|marginRight|border|borderRadius|gap)\s*:/
const BANNED_GLOSSARY_PROP = /\b(?:placeholder|aria-label|label|title)="[^"]*\b(root causes?|severit(?:y|ies))\b[^"]*"/i

for (const tsxPath of tsxFiles) {
  const rel = relative(frontendSrc, tsxPath).replaceAll('\\', '/')
  const text = readFileSync(tsxPath, 'utf8')
  const lines = text.split('\n')

  lines.forEach((line, idx) => {
    if (/^\s*(\*|\/\/)/.test(line)) return

    if (/\bwindow\.(confirm|alert|prompt)\s*\(/.test(line)) {
      problems.push(`${rel}:${idx + 1}: use FormDialog instead of window.confirm/alert/prompt`)
    }
    if (/<select[\s>]/.test(line)) {
      problems.push(`${rel}:${idx + 1}: use FormSelect or FilterMenu instead of native <select>`)
    }
    if (/style=\{\{/.test(line)) {
      if (BANNED_LAYOUT_STYLE_KEYS.test(line)) {
        problems.push(`${rel}:${idx + 1}: move static spacing/typography/border styles out of inline style={{}} into CSS`)
      }
      const colorMatch = line.match(/\b(?:color|background|backgroundColor)\s*:\s*(['"`][^'"`]+['"`])/)
      if (colorMatch && !colorMatch[1].includes('var(--')) {
        problems.push(`${rel}:${idx + 1}: inline style color/background must use var(--*) token or move to CSS`)
      }
    }
    const glossaryMatch = line.match(BANNED_GLOSSARY_PROP)
    if (glossaryMatch) {
      problems.push(
        `${rel}:${idx + 1}: banned Glossary term '${glossaryMatch[1]}' in UI prop (use 'test' / 'issue' / status pills; see frontend/AGENTS.md)`,
      )
    }

    if (isCoreRepo) {
      for (const m of line.matchAll(/\bclassName="([^"{}$]+)"/g)) {
        for (const token of m[1].trim().split(/\s+/)) {
          if (!token) continue
          if (token === 'chip') {
            problems.push(`${rel}:${idx + 1}: '.chip' is retired; use StatusPill or .tag`)
            continue
          }
          if (!declaredClasses.has(token) && !BASELINE_STRUCTURAL_HOOKS.has(token)) {
            problems.push(`${rel}:${idx + 1}: undefined CSS class '${token}' (declare in src/styles/*.css)`)
          }
        }
      }
    }
  })
}

if (problems.length > 0) {
  console.error(problems.join('\n'))
  console.error(`\n${problems.length} design governance violation(s). Read frontend/AGENTS.md.`)
  process.exit(1)
}

console.log(`design governance check: ok (${tsxFiles.length} TSX, ${cssFiles.length} CSS files)`)
