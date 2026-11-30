import type { Product } from '../types'

/**
 * The product mark (logo direction A, "chain check"): two linked steps, then
 * a larger final node.
 */
export function BrandMark({ size = 30 }: { product?: Product; size?: number }) {
  return (
    <svg className="brand-mark" width={size} height={size} viewBox="0 0 48 48" aria-hidden="true">
      <rect className="brand-mark-bg" width="48" height="48" rx="11" />
      <path className="brand-mark-line" d="M11 30 L20 21 L28 27" />
      <circle className="brand-mark-dot" cx="11" cy="30" r="3.4" />
      <circle className="brand-mark-dot" cx="20" cy="21" r="3.4" />
      <circle className="brand-mark-dot" cx="34" cy="21" r="8" />
      <path className="brand-mark-glyph" d="M30.5 21.2 L33 23.7 L37.6 18.6" />
    </svg>
  )
}

/** The wordmark: "Muster" (a second word, if any, recedes). */
export function Wordmark({ name }: { name: string }) {
  const [first, ...rest] = name.split(' ')
  return (
    <>
      {first}
      {rest.length > 0 && <span className="wordmark-rest"> {rest.join(' ')}</span>}
    </>
  )
}
