import { TOOL_NAMES, type Tool } from '../tools'

function Mark({ tool }: { tool: Tool }) {
  switch (tool) {
    case 'okta':
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect width="24" height="24" rx="6" fill="#007dc1" />
          <circle cx="12" cy="12" r="5.5" fill="none" stroke="#fff" strokeWidth="2.5" />
        </svg>
      )
    case 'workspace':
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path fill="#4285F4" d="M23.5 12.27c0-.85-.08-1.66-.22-2.45H12v4.64h6.45c-.28 1.49-1.13 2.75-2.4 3.6v3h3.88c2.27-2.09 3.57-5.17 3.57-8.79z" />
          <path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3c-1.08.72-2.45 1.15-4.05 1.15-3.12 0-5.76-2.11-6.7-4.95H1.28v3.1C3.24 21.3 7.32 24 12 24z" />
          <path fill="#FBBC05" d="M5.3 14.29c-.24-.72-.38-1.49-.38-2.29s.14-1.57.38-2.29v-3.1H1.28C.46 8.32 0 10.12 0 12s.46 3.68 1.28 5.39l4.02-3.1z" />
          <path fill="#EA4335" d="M12 4.77c1.76 0 3.34.61 4.58 1.79l3.44-3.44C17.95 1.19 15.24 0 12 0 7.32 0 3.24 2.7 1.28 6.61l4.02 3.1C6.24 6.88 8.88 4.77 12 4.77z" />
        </svg>
      )
    case 'gcp':
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 1.5 L21 6.5 L21 12" fill="none" stroke="#EA4335" strokeWidth="2.4" strokeLinecap="round" />
          <path d="M21 12 L21 17.5 L12 22.5" fill="none" stroke="#FBBC05" strokeWidth="2.4" strokeLinecap="round" />
          <path d="M12 22.5 L3 17.5 L3 12" fill="none" stroke="#34A853" strokeWidth="2.4" strokeLinecap="round" />
          <path d="M3 12 L3 6.5 L12 1.5" fill="none" stroke="#4285F4" strokeWidth="2.4" strokeLinecap="round" />
          <circle cx="12" cy="12" r="3.4" fill="var(--panel)" stroke="#5f6368" strokeWidth="1.6" />
        </svg>
      )
    case 'github':
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path
            fill="currentColor"
            fillRule="evenodd"
            clipRule="evenodd"
            d="M12 1.5C6.2 1.5 1.5 6.2 1.5 12c0 4.65 3.01 8.59 7.19 9.98.53.1.72-.23.72-.51 0-.25-.01-.92-.01-1.8-2.92.63-3.54-1.41-3.54-1.41-.48-1.22-1.17-1.54-1.17-1.54-.95-.65.07-.64.07-.64 1.05.07 1.61 1.08 1.61 1.08.94 1.6 2.46 1.14 3.06.87.09-.68.37-1.14.67-1.4-2.33-.26-4.78-1.17-4.78-5.19 0-1.15.41-2.08 1.08-2.82-.11-.26-.47-1.33.1-2.77 0 0 .88-.28 2.89 1.08a10.1 10.1 0 0 1 5.26 0c2-1.36 2.89-1.08 2.89-1.08.57 1.44.21 2.51.1 2.77.68.74 1.08 1.67 1.08 2.82 0 4.03-2.46 4.92-4.8 5.18.38.33.71.97.71 1.96 0 1.41-.01 2.55-.01 2.9 0 .28.19.61.73.51A10.51 10.51 0 0 0 22.5 12c0-5.8-4.7-10.5-10.5-10.5Z"
          />
        </svg>
      )
    case 'slack':
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect x="9.9" y="2" width="4.2" height="7.6" rx="2.1" fill="#36c5f0" />
          <rect x="9.9" y="14.4" width="4.2" height="7.6" rx="2.1" fill="#e01e5a" />
          <rect x="2" y="9.9" width="7.6" height="4.2" rx="2.1" fill="#ecb22e" />
          <rect x="14.4" y="9.9" width="7.6" height="4.2" rx="2.1" fill="#2eb67d" />
        </svg>
      )
    case 'workday':
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect width="24" height="24" rx="6" fill="#f28a00" />
          <text x="12" y="16.5" textAnchor="middle" fontSize="11.5" fontWeight="700" fill="#fff" fontFamily="system-ui, sans-serif">W</text>
        </svg>
      )
    case 'idp':
      // An identity provider the product has no mark for: a person badge, not "?".
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect width="24" height="24" rx="6" fill="var(--muted)" />
          <circle cx="12" cy="9.5" r="3.4" fill="var(--on-brand)" />
          <path d="M5.8 18.5c.9-3 3.3-4.5 6.2-4.5s5.3 1.5 6.2 4.5" fill="none" stroke="var(--on-brand)" strokeWidth="2.2" strokeLinecap="round" />
        </svg>
      )
    default:
      return (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="12" cy="12" r="10" fill="var(--line)" />
          <text x="12" y="16.5" textAnchor="middle" fontSize="12" fontWeight="700" fill="var(--muted)" fontFamily="system-ui, sans-serif">?</text>
        </svg>
      )
  }
}

interface ToolIconProps {
  tool: Tool
  size?: number
  label?: boolean
}

export function ToolIcon({ tool, size = 16, label = false }: ToolIconProps) {
  return (
    <span
      className="tool-icon"
      style={{ width: size, height: size }}
      role="img"
      aria-label={label ? TOOL_NAMES[tool] : undefined}
      aria-hidden={label ? undefined : true}
      title={TOOL_NAMES[tool]}
    >
      <Mark tool={tool} />
    </span>
  )
}
