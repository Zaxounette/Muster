import type { ReactNode } from 'react'
import {
  Toast,
  ToastClose,
  ToastDescription,
  ToastRegion,
  ToastTitle,
  createToaster,
} from '@ui-sdk/react/toast'

export type AppToaster = ReturnType<typeof createToaster<ReactNode>>

interface AppToastProps {
  toaster: AppToaster
}

export function AppToast({ toaster }: AppToastProps) {
  return (
    <ToastRegion toaster={toaster} className="toast-region">
      {() => (
        <Toast className="toast">
          <div className="toast-body">
            <ToastTitle className="toast-title" />
            <ToastDescription className="toast-description" />
          </div>
          <ToastClose className="toast-close" aria-label="Dismiss">
            ×
          </ToastClose>
        </Toast>
      )}
    </ToastRegion>
  )
}
