import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'

export function Toast({ children }: { children: ReactNode }) {
  return createPortal(children, document.getElementById('notifications')!)
}
