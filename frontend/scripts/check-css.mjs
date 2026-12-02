// The visual system check (design critique, Next 9 & Phase 6 #66).
// Fails when CSS uses raw values where tokens exist, undefined var(--*),
// !important outside prefers-reduced-motion, hardcoded colors in TSX, or native <select>.
// Run by `npm run lint`, so CI runs it too.
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { join, relative } from 'node:path'

const root = new URL('../src/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')
const problems = []

const UI_SDK_VAR_PREFIXES = [
  '--segmented-control-',
  '--select-',
  '--dialog-',
  '--popover-',
  '--menu-',
  '--meter-',
  '--input-',
  '--switch-',
  '--checkbox-',
  '--tabs-',
  '--tooltip-',
  '--drawer-',
]

const TSX_COLOR_ALLOWLIST = new Set([
  'components/ToolIcon.tsx',
  'commercial/OwnerPanel.tsx',
])

const HEX_OR_RGB_IN_TSX = /#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b|\brgba?\(/g

function collectDeclaredVars(css) {
  const vars = new Set()
  for (const m of css.matchAll(/(--[a-zA-Z0-9_-]+)\s*:/g)) {
    vars.add(m[1])
  }
  return vars
}

function isAllowedUiSdkVar(name) {
  return UI_SDK_VAR_PREFIXES.some((prefix) => name.startsWith(prefix))
}

function stripCssComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
}

function checkUndefinedVars(fileLabel, css, globalVars) {
  const cleaned = stripCssComments(css)
  const localVars = collectDeclaredVars(cleaned)
  const lines = cleaned.split('\n')
  lines.forEach((line, idx) => {
    for (const m of line.matchAll(/var\(\s*(--[a-zA-Z0-9_-]+)/g)) {
      const name = m[1]
      if (!globalVars.has(name) && !localVars.has(name) && !isAllowedUiSdkVar(name)) {
        problems.push(`${fileLabel}:${idx + 1}: undefined CSS variable: ${name}`)
      }
    }
  })
}

function checkImportant(fileLabel, css) {
  const cleaned = stripCssComments(css)
  const lines = cleaned.split('\n')
  let inReducedMotion = false
  let reducedMotionDepth = 0

  lines.forEach((line, idx) => {
    if (!inReducedMotion && /@media[^{]*prefers-reduced-motion\s*:\s*reduce/.test(line)) {
      inReducedMotion = true
      reducedMotionDepth = 0
    }
    if (inReducedMotion) {
      for (const ch of line) {
        if (ch === '{') reducedMotionDepth += 1
        else if (ch === '}') {
          reducedMotionDepth -= 1
          if (reducedMotionDepth <= 0) {
            inReducedMotion = false
            reducedMotionDepth = 0
            break
          }
        }
      }
      return
    }
    if (/!important\b/.test(line)) {
      problems.push(`${fileLabel}:${idx + 1}: avoid !important outside prefers-reduced-motion`)
    }
  })
}

function checkCss(fileLabel, css, globalVars) {
  // Tokens live in tokens.css (and :root); everything else must use them.
  const isTokensFile = fileLabel === 'styles/tokens.css'
  const rootIdx = css.indexOf(':root {')
  const rootEnd = rootIdx >= 0 ? css.indexOf('}', rootIdx) + 1 : 0
  const body = isTokensFile ? '' : css.slice(rootEnd)
  const lineOf = (index) => css.slice(0, rootEnd + index).split('\n').length

  function each(re, test, message) {
    for (const m of body.matchAll(re)) {
      if (!test(m)) problems.push(`${fileLabel}:${lineOf(m.index)}: ${message}: ${m[0].trim()}`)
    }
  }

  each(/font-size:\s*([^;}]+)/g, (m) => /^(var\(--text-(xs|sm|base|md|lg|xl)\)|inherit)$/.test(m[1].trim()),
    'use a --text-* token')
  each(/(?<![-\w])font:\s*([^;}]+)/g, (m) => !/\d(px|pt|rem|em)\b/.test(m[1]), 'use a --text-* token in font')
  each(/font-weight:\s*([^;}]+)/g, (m) => ['400', '500', '600', '700', 'inherit'].includes(m[1].trim()),
    'weights are 400, 500, 600 or 700')
  each(/border-radius:\s*([^;}]+)/g,
    (m) => m[1].trim().split(/\s+/).every((v) => /^(var\(--radius-(control|btn|card|pill)\)|0|50%|inherit)$/.test(v)),
    'use a --radius-* token')
  each(/#[0-9a-fA-F]{3,8}\b|\b(rgba?|hsla?)\(/g, () => false, 'colors only through tokens')
  // M7 (2026-11-17): the 64 px rail below 1200 px and rows that stack at 900 px.
  each(/@media[^{]*\((max|min)-width:\s*(\d+)px\)/g,
    (m) => ['640', '900', '1024', '1199', '641', '901', '1025', '1200'].includes(m[2]),
    'breakpoints are 640, 900, 1024 and 1199')
  each(/border-left:\s*([3-9]|\d\d)px/g, () => false, 'no colored left borders on cards')

  checkUndefinedVars(fileLabel, css, globalVars)
  checkImportant(fileLabel, css)
}

const tokensPath = join(root, 'styles', 'tokens.css')
const stylesCssText = readFileSync(join(root, 'styles.css'), 'utf8')
const globalVars = collectDeclaredVars(
  existsSync(tokensPath) ? readFileSync(tokensPath, 'utf8') : stylesCssText,
)

const cssFiles = [['styles.css', stylesCssText]]
for (const subdir of ['styles', 'commercial']) {
  const dirPath = join(root, subdir)
  if (!existsSync(dirPath)) continue
  for (const file of readdirSync(dirPath)) {
    if (file.endsWith('.css')) {
      cssFiles.push([`${subdir}/${file}`, readFileSync(join(dirPath, file), 'utf8')])
    }
  }
}

for (const [fileLabel, css] of cssFiles) {
  checkCss(fileLabel, css, globalVars)
}

function walkTsx(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) {
      walkTsx(full, out)
    } else if (entry.name.endsWith('.tsx')) {
      out.push(full)
    }
  }
  return out
}

// One Select: the UI SDK Select (FormSelect or SelectFilter), never native;
// and zero hardcoded hex/rgb colors in TSX outside allowlisted brand marks.
for (const fullPath of walkTsx(root)) {
  const rel = relative(root, fullPath).replaceAll('\\', '/')
  const text = readFileSync(fullPath, 'utf8')
  const allowColors = TSX_COLOR_ALLOWLIST.has(rel)
  text.split('\n').forEach((line, i) => {
    if (/^\s*(\*|\/\/)/.test(line)) return // comments may name it
    if (rel.startsWith('components/') && /<select[\s>]/.test(line)) {
      problems.push(`${rel}:${i + 1}: use FormSelect, not <select>`)
    }
    if (!allowColors) {
      for (const m of line.matchAll(HEX_OR_RGB_IN_TSX)) {
        problems.push(`${rel}:${i + 1}: hardcoded color in TSX (use CSS token): ${m[0]}`)
      }
    }
  })
}

if (problems.length) {
  console.error(problems.join('\n'))
  console.error(`\n${problems.length} visual system problem(s). See ROADMAP, design critique item 9.`)
  process.exit(1)
}
console.log('visual system check: ok')
