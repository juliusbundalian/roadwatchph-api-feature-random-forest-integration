import { useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router'
import { HugeiconsIcon } from '@hugeicons/react'
import {
  Home01Icon,
  MapPinIcon,
  Wrench01Icon,
  ServerStack01Icon,
  PlusSignCircleIcon,
  Menu01Icon,
  Sun01Icon,
  Moon01Icon,
} from '@hugeicons/core-free-icons'
import { useTheme } from '@/hooks/useTheme'

const navItems = [
  { to: '/', label: 'Dashboard', icon: Home01Icon },
  { to: '/detections', label: 'Detections', icon: MapPinIcon },
  { to: '/materials', label: 'Materials', icon: Wrench01Icon },
  { to: '/devices/register', label: 'Register Device', icon: PlusSignCircleIcon },
]

const pageTitles: Record<string, string> = {
  '/': 'Dashboard',
  '/detections': 'Detections',
  '/materials': 'Materials',
  '/devices/register': 'Device Registration',
}

export function Layout() {
  const [collapsed, setCollapsed] = useState(false)
  const location = useLocation()
  const currentTitle = pageTitles[location.pathname] ?? 'RoadWatch'
  const { theme, toggle } = useTheme()

  return (
    <div className="flex min-h-screen">
      <aside className={`${collapsed ? 'w-16' : 'w-64'} flex flex-col bg-muted/90 transition-all duration-200`}>
        <div className="flex h-14 items-center gap-2 px-4 pt-2">
          <HugeiconsIcon icon={ServerStack01Icon} className="size-6 shrink-0 text-primary" />
          {!collapsed && <span className="font-semibold">RoadWatch</span>}
        </div>
        <nav className="flex flex-1 flex-col gap-1 p-3">
          {navItems.map(({ to, label, icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === '/'}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                  isActive
                    ? 'bg-primary/10 text-primary'
                    : 'text-muted-foreground hover:bg-primary/10 hover:text-primary'
                }`
              }
            >
              <HugeiconsIcon icon={icon} className="size-5 shrink-0" />
              {!collapsed && <span>{label}</span>}
            </NavLink>
          ))}
        </nav>
      </aside>
      <main className="flex flex-1 flex-col bg-muted/90 p-4">
        <section className="flex flex-1 flex-col rounded-lg bg-card">
          <header className="flex h-14 items-center gap-3 border-b px-6">
            <button
              onClick={() => setCollapsed(!collapsed)}
              className="rounded-md p-1 text-muted-foreground hover:bg-accent"
            >
              <HugeiconsIcon icon={Menu01Icon} className="size-5" />
            </button>
            <h1 className="text-lg font-semibold">{currentTitle}</h1>
            <button
              onClick={toggle}
              className="ml-auto rounded-md p-1 text-muted-foreground hover:bg-accent"
            >
              {theme === 'dark' ? <HugeiconsIcon icon={Sun01Icon} className="size-5" /> : <HugeiconsIcon icon={Moon01Icon} className="size-5" />}
            </button>
          </header>
          <div className="flex-1 p-6">
            <Outlet />
          </div>
        </section>
      </main>
    </div>
  )
}
