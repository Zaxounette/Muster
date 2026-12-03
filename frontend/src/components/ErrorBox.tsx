interface ErrorBoxProps {
  error: string
  onRetry?: () => void
}

export function ErrorBox({ error, onRetry }: ErrorBoxProps) {
  return (
    <div className="error-box" role="alert">
      <span>{error}</span>
      {onRetry && (
        <button type="button" className="btn small" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  )
}
