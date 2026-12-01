/**
 * The connected identity provider's name, for text that the UI composes.
 * Text is shown exactly as written: nothing rewrites words after the fact
 * (user decision, 2026-11-19). A template that names the identity provider
 * puts the name in itself: `Not in ${theIdp()}`.
 */
let name = ''

export function setIdpName(next: string | null | undefined): void {
  name = next ?? ''
}

export function idpName(): string {
  return name
}

/** "Okta", or "the identity provider" when none is connected: for running text. */
export function theIdp(): string {
  return name || 'the identity provider'
}

/** "Okta", or "Identity provider": at the start of a label or a sentence. */
export function idpTitle(): string {
  return name || 'Identity provider'
}

/** "Okta", or "The identity provider": at the start of a sentence. */
export function TheIdp(): string {
  return name || 'The identity provider'
}
