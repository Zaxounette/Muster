import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { ErrorBoundary } from './components/ErrorBoundary'
import { initTheme } from './theme'
import './styles.css'

initTheme()

// Auto-load optional commercial bundle when present (no-op in Core).
import.meta.glob('./commercial/index.{ts,tsx}', { eager: true })

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </StrictMode>,
)
