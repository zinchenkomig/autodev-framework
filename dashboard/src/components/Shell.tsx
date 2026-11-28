'use client'

import { FolderGit2, ListTodo, MessagesSquare, Plus, Settings } from 'lucide-react'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { createContext, useContext, useEffect, useState } from 'react'
import { api, type Project, type Task } from '@/lib/api'
import { fetchOverview } from '@/lib/feed'
import { cx, time } from '@/lib/format'
import { ALL_PROJECTS, usePoll, useProjectFilter } from '@/lib/hooks'
import { ProjectChatSheet } from './Chat'
import { NewTaskSheet } from './NewTaskSheet'
import { Button } from './ui'

const NAV = [
  { href: '/', label: 'Задачи', icon: ListTodo },
  { href: '/chats', label: 'Чаты', icon: MessagesSquare },
  { href: '/projects', label: 'Проекты', icon: FolderGit2 },
]

/** What the shell shares with every screen. */
interface ShellState {
  /** All projects; null while loading. */
  projects: Project[] | null
  /** The project the owner narrowed the lists to (ALL_PROJECTS: none), one for the whole app. */
  filter: string
  setFilter: (id: string) => void
  /** The task just created with «＋ Задача», for the home screen to bring into view. */
  created: Task | null
  /** Opens the new-task sheet. */
  newTask: () => void
  /** Counts again what waits for the owner: call after something they did changed it. */
  refresh: () => void
  /** The screen the owner came from inside the app, if any: a back link to it can simply go back. */
  cameFrom: string | null
}

const ShellContext = createContext<ShellState>({
  projects: null,
  filter: ALL_PROJECTS,
  setFilter: () => {},
  created: null,
  newTask: () => {},
  refresh: () => {},
  cameFrom: null,
})

export const useShell = () => useContext(ShellContext)

function isActive(pathname: string, href: string) {
  return href === '/' ? pathname === '/' || pathname.startsWith('/tasks') : pathname.startsWith(href)
}

/** Is anyone working; leads to the settings, where each agent's task and the pause are. */
function WorkerStatus() {
  const { data, error } = usePoll(api.status, 10000)
  if (error) return <Dot tone="bad" label="API недоступен" />
  if (!data) return null
  if (!data.worker_online) return <Dot tone="bad" label="Агенты не на связи" />
  if (data.paused_until) return <Dot tone="warn" label={`Лимит Claude до ${time(data.paused_until).slice(0, 5)}`} />
  if (!data.developers_enabled) return <Dot tone="warn" label="Агенты на паузе" />
  const busy = data.slots.filter((s) => s.status === 'working').length
  return <Dot tone="ok" label={busy ? `Агенты: ${busy} из ${data.slots.length} заняты` : 'Агенты свободны'} />
}

function Dot({ tone, label }: { tone: 'ok' | 'warn' | 'bad'; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-muted">
      <span
        className={cx(
          'h-2 w-2 shrink-0 rounded-full',
          tone === 'ok' && 'bg-ok',
          tone === 'warn' && 'bg-warn',
          tone === 'bad' && 'bg-bad',
        )}
      />
      {label}
    </span>
  )
}

/** How many things wait for the owner, on the «Задачи» nav item. */
function Count({ n, className }: { n: number; className?: string }) {
  if (!n) return null
  return (
    <span className={cx('rounded-full bg-bad px-1.5 text-[11px] font-semibold leading-4 text-white', className)}>{n}</span>
  )
}

/** The frame of every screen: where you are, what waits for you, and «＋ Задача» always at hand. */
export function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()
  const router = useRouter()
  const { data: overview, refresh } = usePoll(fetchOverview, 15000)
  const projects = overview?.projects ?? null
  const [filter, setFilter] = useProjectFilter('autodev.project', projects)
  const [creating, setCreating] = useState(false)
  const [created, setCreated] = useState<Task | null>(null)
  const [discussing, setDiscussing] = useState<{ projectId: string; chatId: string | null } | null>(null)
  // The path before this one, kept from render to render.
  const [trail, setTrail] = useState<{ now: string; before: string | null }>({ now: pathname, before: null })
  if (trail.now !== pathname) {
    setTrail({ now: pathname, before: trail.now })
    setDiscussing(null) // a link in the chat led away: the chat doesn't stay over the next screen
  }

  // The mark on the new task's card is for the moment the owner looks for it.
  useEffect(() => {
    if (!created) return
    const timer = setTimeout(() => setCreated(null), 6000)
    return () => clearTimeout(timer)
  }, [created])

  // On a project's own pages a new task is for that project; elsewhere, for the one the lists are narrowed to.
  const here = pathname.match(/^\/projects\/([^/]+)/)?.[1]
  const target = here && here !== 'new' ? here : filter === ALL_PROJECTS ? null : filter

  function onCreated(task: Task) {
    // In another project's list the new task wouldn't show.
    if (filter !== ALL_PROJECTS && task.project_id !== filter) setFilter(task.project_id ?? ALL_PROJECTS)
    setCreated(task)
    refresh()
    if (pathname !== '/') router.push('/')
  }

  const count = (href: string) => (href === '/' ? (overview?.waiting ?? 0) : 0)
  return (
    <ShellContext.Provider value={{ projects, filter, setFilter, created, newTask: () => setCreating(true), refresh, cameFrom: trail.before }}>
      <div className="min-h-dvh">
        <header className="sticky top-0 z-30 border-b border-line bg-bg/85 pt-[env(safe-area-inset-top)] backdrop-blur">
          <div className="mx-auto flex h-14 max-w-7xl items-center gap-4 px-4">
            <Link href="/" className="flex items-center gap-2 font-semibold">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src="/icon-192.png" alt="" className="h-7 w-7 rounded-lg" />
              AutoDev
            </Link>
            <nav className="hidden gap-1 sm:flex">
              {NAV.map(({ href, label }) => (
                <Link
                  key={href}
                  href={href}
                  className={cx(
                    'rounded-lg px-3 py-1.5 text-sm',
                    isActive(pathname, href) ? 'bg-surface-2 font-medium' : 'text-muted hover:text-fg',
                  )}
                >
                  {label}
                  <Count n={count(href)} className="ml-1.5" />
                </Link>
              ))}
            </nav>
            {/* On a phone the same button is the last cell of the bottom bar. */}
            <div className="ml-auto hidden sm:block">
              <Button size="sm" variant="primary" onClick={() => setCreating(true)}>
                <Plus size={16} /> Задача
              </Button>
            </div>
            <Link
              href="/settings"
              className="ml-auto flex items-center gap-3 rounded-lg py-1.5 pl-2 hover:bg-surface-2 sm:ml-0"
              aria-label="Настройки"
            >
              <WorkerStatus />
              <Settings size={20} className={cx('mr-1', pathname.startsWith('/settings') ? 'text-accent' : 'text-muted')} />
            </Link>
          </div>
        </header>

        <main className="mx-auto max-w-7xl px-4 pb-28 pt-4 sm:pb-10">{children}</main>

        <nav className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-bg/95 pb-[env(safe-area-inset-bottom)] backdrop-blur sm:hidden">
          <div className="grid grid-cols-4">
            {NAV.map(({ href, label, icon: Icon }) => (
              <Link
                key={href}
                href={href}
                className={cx(
                  'flex flex-col items-center gap-0.5 py-2 text-[11px]',
                  isActive(pathname, href) ? 'text-accent' : 'text-muted',
                )}
              >
                <span className="relative">
                  <Icon size={22} />
                  <Count n={count(href)} className="absolute -right-2.5 -top-1.5" />
                </span>
                {label}
              </Link>
            ))}
            <button
              onClick={() => setCreating(true)}
              className="flex flex-col items-center gap-0.5 py-2 text-[11px] font-medium text-accent active:scale-95"
              aria-label="Новая задача"
            >
              <span className="flex h-[22px] w-10 items-center justify-center rounded-full bg-accent text-accent-fg">
                <Plus size={18} strokeWidth={2.5} />
              </span>
              Задача
            </button>
          </div>
        </nav>

        <NewTaskSheet
          open={creating && projects !== null}
          onClose={() => setCreating(false)}
          projects={projects ?? []}
          defaultProject={target}
          onCreated={onCreated}
          onDiscuss={(projectId, chatId) => setDiscussing({ projectId, chatId })}
        />

        {discussing && (
          <ProjectChatSheet
            open
            onClose={() => setDiscussing(null)}
            projectId={discussing.projectId}
            openChat={discussing.chatId}
            onChange={refresh}
          />
        )}
      </div>
    </ShellContext.Provider>
  )
}
