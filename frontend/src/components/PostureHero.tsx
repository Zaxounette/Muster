export type PostureBucket = 'all' | 'failing' | 'pending' | 'passing'

export interface PostureHeroProps {
  total: number
  shownCount: number
  failing: number
  pending: number
  passing: number
  stuck?: number
  activeBucket: PostureBucket
  onSelectBucket: (bucket: PostureBucket) => void
  onClearFilter?: () => void
  isFiltered?: boolean
  eyebrow?: string
  unitLabel?: string
  subline?: string | null
  failingSub?: string
  pendingSub?: string
  passingSub?: string
  ariaLabel?: string
}

export function PostureHero({
  total,
  shownCount,
  failing,
  pending,
  passing,
  stuck = 0,
  activeBucket,
  onSelectBucket,
  onClearFilter,
  isFiltered: isFilteredProp,
  eyebrow = 'Continuous Verification Posture',
  unitLabel = 'tests conformant',
  subline = null,
  failingSub: failingSubProp,
  pendingSub = 'Within SLA window',
  passingSub = 'Conformant tests',
  ariaLabel = 'Posture summary',
}: PostureHeroProps) {
  const denom = Math.max(total, 1)
  const passPct = Math.round((100 * passing) / denom)
  const immediateRisks = stuck > 0 && stuck < failing ? failing - stuck : 0
  const failingSub =
    failingSubProp ??
    (immediateRisks > 0 ? `${stuck} past SLA · ${immediateRisks} immediate risks` : 'Past SLA or immediate risk')

  const toggle = (target: 'failing' | 'pending' | 'passing') => {
    onSelectBucket(activeBucket === target ? 'all' : target)
  }

  const isFiltered = isFilteredProp ?? (activeBucket !== 'all' || shownCount < total)
  const handleClear = onClearFilter ?? (() => onSelectBucket('all'))

  return (
    <div className="posture-hero" role="region" aria-label={ariaLabel}>
      <div className="posture-hero-top">
        <div className="posture-hero-title-block">
          <span className="posture-hero-eyebrow">{eyebrow}</span>
          <div className="posture-hero-headline">
            <span>{passPct}%</span>
            <span className="posture-hero-headline-sub">
              {passing} of {total} {unitLabel}
            </span>
          </div>
          {isFiltered ? (
            <div>
              <button type="button" className="posture-hero-reset" onClick={handleClear}>
                Filtered to {shownCount} of {total} · Clear ×
              </button>
            </div>
          ) : (
            <span className="posture-hero-pod-sub">
              {subline ?? 'Select any status pod to filter the table'}
            </span>
          )}
        </div>

        <div className="posture-hero-pods">
          <button
            type="button"
            className={`posture-hero-pod${activeBucket === 'failing' ? ' posture-hero-pod-sel-bad' : activeBucket !== 'all' ? ' posture-hero-pod-dim' : ''}`}
            aria-pressed={activeBucket === 'failing'}
            onClick={() => toggle('failing')}
          >
            <div className="posture-hero-pod-head">
              <span className="posture-hero-pod-title">
                <span className="posture-hero-dot posture-hero-dot-bad" />
                Failing
              </span>
              {activeBucket === 'failing' && <span className="posture-hero-active-chip">Active</span>}
            </div>
            <div className="posture-hero-num-bad">{failing}</div>
            <span className="posture-hero-pod-sub">{failingSub}</span>
          </button>

          <button
            type="button"
            className={`posture-hero-pod${activeBucket === 'pending' ? ' posture-hero-pod-sel-warn' : activeBucket !== 'all' ? ' posture-hero-pod-dim' : ''}`}
            aria-pressed={activeBucket === 'pending'}
            onClick={() => toggle('pending')}
          >
            <div className="posture-hero-pod-head">
              <span className="posture-hero-pod-title">
                <span className="posture-hero-dot posture-hero-dot-warn" />
                Pending
              </span>
              {activeBucket === 'pending' && <span className="posture-hero-active-chip">Active</span>}
            </div>
            <div className="posture-hero-num-warn">{pending}</div>
            <span className="posture-hero-pod-sub">{pendingSub}</span>
          </button>

          <button
            type="button"
            className={`posture-hero-pod${activeBucket === 'passing' ? ' posture-hero-pod-sel-ok' : activeBucket !== 'all' ? ' posture-hero-pod-dim' : ''}`}
            aria-pressed={activeBucket === 'passing'}
            onClick={() => toggle('passing')}
          >
            <div className="posture-hero-pod-head">
              <span className="posture-hero-pod-title">
                <span className="posture-hero-dot posture-hero-dot-ok" />
                Passing
              </span>
              {activeBucket === 'passing' && <span className="posture-hero-active-chip">Active</span>}
            </div>
            <div className="posture-hero-num-ok">{passing}</div>
            <span className="posture-hero-pod-sub">{passingSub}</span>
          </button>
        </div>
      </div>

      <div className="posture-hero-track" role="img" aria-label={`${failing} failing, ${pending} pending, ${passing} passing`}>
        {failing > 0 && (
          <span
            className={`posture-hero-rail-bad${activeBucket !== 'all' && activeBucket !== 'failing' ? ' posture-hero-rail-dim' : ''}`}
            style={{ flex: failing }}
          />
        )}
        {pending > 0 && (
          <span
            className={`posture-hero-rail-warn${activeBucket !== 'all' && activeBucket !== 'pending' ? ' posture-hero-rail-dim' : ''}`}
            style={{ flex: pending }}
          />
        )}
        {passing > 0 && (
          <span
            className={`posture-hero-rail-ok${activeBucket !== 'all' && activeBucket !== 'passing' ? ' posture-hero-rail-dim' : ''}`}
            style={{ flex: passing }}
          />
        )}
      </div>
    </div>
  )
}
