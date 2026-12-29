import { AppIcon } from '../../components/AppIcon'

export function ActionsButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" className="icon-button" aria-label="Действия" aria-haspopup="dialog" title="Действия" onClick={onClick}>
      <AppIcon name="service" />
    </button>
  )
}
