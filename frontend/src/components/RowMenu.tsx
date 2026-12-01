import { Menu, MenuContent, MenuItem, MenuTrigger } from '@ui-sdk/react/menu'

export interface RowMenuItem {
  key: string
  text: string
  run: () => void
}

/** The "⋯" menu at the end of a row (design critique, Next 11). */
export function RowMenu({ items, label }: { items: RowMenuItem[]; label: string }) {
  if (items.length === 0) return null
  return (
    <Menu>
      <MenuTrigger
        className="btn ghost small row-menu-trigger"
        aria-label={label}
        onClick={(event) => event.stopPropagation()}
      >
        <span aria-hidden="true">⋯</span>
      </MenuTrigger>
      <MenuContent className="menu-popup" align="end">
        {items.map((item) => (
          <MenuItem key={item.key} className="menu-item" onSelect={item.run}>
            {item.text}
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  )
}
