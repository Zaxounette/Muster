import { useSetupInfo } from '../setupContext'

/**
 * An empty list says why it is empty (design critique, Later 13): no
 * connector, no pass yet, or the filters.
 */
export function EmptyState({ filtered }: { filtered: string }) {
  const { connectors, passes, openSetup } = useSetupInfo()
  if (connectors === 0) {
    return (
      <div className="empty empty-cause">
        <span>Nothing to show yet: no integration is set up.</span>
        {openSetup && (
          <button type="button" className="btn small" onClick={openSetup}>
            Open the setup steps
          </button>
        )}
      </div>
    )
  }
  if (passes === 0) {
    return <div className="empty">The first reconcile pass did not finish yet. The list fills after it.</div>
  }
  return <div className="empty">{filtered}</div>
}
