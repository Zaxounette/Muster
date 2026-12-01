// The visual system check (design critique, Next 9). Fails when styles.css
// or src/styles/*.css uses a raw value where a token exists, or when a
// component uses a native <select>. Run by `npm run lint`, so CI runs it too.
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'

const root = new URL('../src/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')
const problems = []

function checkCss(fileLabel, css) {
  // Tokens live in :root; everything after it must use them.
  const rootIdx = css.indexOf(':root {')
  const rootEnd = rootIdx >= 0 ? css.indexOf('}', rootIdx) + 1 : 0
  const body = css.slice(rootEnd)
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
}

checkCss('styles.css', readFileSync(join(root, 'styles.css'), 'utf8'))
const stylesDir = join(root, 'styles')
if (existsSync(stylesDir)) {
  for (const file of readdirSync(stylesDir)) {
    if (file.endsWith('.css')) {
      checkCss(`styles/${file}`, readFileSync(join(stylesDir, file), 'utf8'))
    }
  }
}

// One Select: the UI SDK Select (FormSelect or SelectFilter), never native.
const components = join(root, 'components')
for (const file of readdirSync(components)) {
  const text = readFileSync(join(components, file), 'utf8')
  text.split('\n').forEach((line, i) => {
    if (/^\s*(\*|\/\/)/.test(line)) return // comments may name it
    if (/<select[\s>]/.test(line)) problems.push(`components/${file}:${i + 1}: use FormSelect, not <select>`)
  })
}

if (problems.length) {
  console.error(problems.join('\n'))
  console.error(`\n${problems.length} visual system problem(s). See ROADMAP, design critique item 9.`)
  process.exit(1)
}
console.log('visual system check: ok')
