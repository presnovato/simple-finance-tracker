import { Toast } from './components/Toast'
import { Component, StrictMode, type ErrorInfo, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './App'
import { IconProvider } from './components/AppIcon'
import './styles.css'
import './notifications.css'
import 'tg-mini-app-uikit/style.css'
import { initTelegram } from './telegram'

interface ErrorBoundaryProps {
  children: ReactNode
}

interface ErrorBoundaryState {
  error: Error | null
}

class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null }

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    return { error: error instanceof Error ? error : new Error(String(error)) }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('TMA render failed', error, info)
  }

  render(): ReactNode {
    if (this.state.error) {
      return (
        <Toast><div className="page-state error notification-toast" role="alert" aria-live="assertive">
          <p>Не удалось открыть приложение.</p>
          <button className="text-button" onClick={() => window.location.reload()}>Перезагрузить</button>
        </div></Toast>
      )
    }

    return this.props.children
  }
}

try {
  if (!window.Telegram?.WebApp) await import('@tg-mini-app/telegram/bridge')
  initTelegram()
} catch (error) {
  console.warn('Telegram WebApp initialization failed', error)
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary><IconProvider><App /></IconProvider></ErrorBoundary>
  </StrictMode>,
)
