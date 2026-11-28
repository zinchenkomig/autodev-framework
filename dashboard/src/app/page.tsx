'use client'

import { Loader2, MessageCircleQuestion, Plus, Rocket } from 'lucide-react'
import Link from 'next/link'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ChatSheet, PROJECT_CHAT_HINT } from '@/components/Chat'
import { ProjectChips } from '@/components/ProjectChips'
import { useShell } from '@/components/Shell'
import { TaskCard } from '@/components/TaskCard'
import { ProposalActions } from '@/components/task/ProposalActions'
import { Badge, Button, Card, Empty, ErrorNote } from '@/components/ui'
import { api, type Chat, type Task } from '@/lib/api'
import { CLOSED, OPEN, buildFeed, type Shipment } from '@/lib/feed'
import { ago, plural } from '@/lib/format'
import { ALL_PROJECTS, usePoll } from '@/lib/hooks'
import type { Stack } from '@/lib/stack'

/** How much of «Готово» shows before «Показать ещё»; how much of any folded list after. */
const DONE_SHOWN = 5
const MORE = 30
/** How many finished tasks are loaded for «Готово» and what is folded under it. */
const CLOSED_LOADED = 100

/** The home screen: every task under whose move it is — the owner's, the agents', nobody's. */
export default function Home() {
  const { projects, filter: projectFilter, setFilter, created, refresh: recount } = useShell()
  const [chat, setChat] = useState<Chat | null>(null) // the chat opened from «Ждут вас»
  const [allDone, setAllDone] = useState(false)
  const [showDropped, setShowDropped] = useState(false)
  // Proposals answered here stay where they were until the owner leaves: the list doesn't jump under the finger.
  const [decided, setDecided] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const filter = projectFilter === ALL_PROJECTS ? undefined : projectFilter
  // Everything unfinished, however old, and the latest of what is finished.
  const open = usePoll(() => api.tasksIn(OPEN, filter), 5000, [filter], `open:${filter}`)
  const closed = usePoll(() => api.tasksIn(CLOSED, filter, CLOSED_LOADED), 30000, [filter], `closed:${filter}`)
  const releases = usePoll(() => api.releases(filter), 15000, [filter], `releases:${filter}`)
  const chats = usePoll(() => api.pendingChats(filter), 15000, [filter], `chats:${filter}`)

  const tasks = useMemo(() => (open.data && closed.data ? [...open.data, ...closed.data] : null), [open.data, closed.data])

  const feed = useMemo(
    () => buildFeed(tasks ?? [], (projects ?? []).filter((p) => !filter || p.id === filter), releases.data ?? [], chats.data ?? []),
    [tasks, projects, releases.data, chats.data, filter],
  )

  // A task created with «＋ Задача» may land below the fold: load it and bring it into view, once.
  const refreshOpen = open.refresh
  useEffect(() => {
    if (created) refreshOpen()
  }, [created, refreshOpen])
  const shown = useRef<string | null>(null)
  useEffect(() => {
    if (!created || shown.current === created.id) return
    const card = document.getElementById(`task-${created.id}`)
    if (!card) return
    shown.current = created.id
    card.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [created, open.data])

  const projectList = projects ?? []
  const byId = new Map(projectList.map((p) => [p.id, p]))
  const mixed = !filter && projectList.length > 1
  const loaded = tasks !== null
  // A decision moves a task from one list to the other.
  const refreshTasks = () => Promise.all([open.refresh(), closed.refresh()])
  const shipments = (state: Shipment['state']) =>
    feed.shipments.filter((s) => s.state === state).map((s) => <ShipmentRow key={s.project.id} shipment={s} />)

  /** A decision made right in the list. */
  async function act(request: () => Promise<Task>) {
    setBusy(true)
    setError(null)
    try {
      const task = await request()
      setDecided((ids) => [...ids, task.id])
      recount()
      await refreshTasks()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const card = (s: Stack) => (
    <TaskCard key={s.task.id} {...s} project={byId.get(s.task.project_id ?? '')} mixed={mixed} highlight={s.task.id === created?.id}>
      {s.task.status === 'proposed' && <ProposalActions task={s.task} busy={busy} act={act} />}
    </TaskCard>
  )

  const chips = projectList.length > 1 && (
    <ProjectChips items={[{ id: ALL_PROJECTS, name: 'Все проекты' }, ...projectList]} value={projectFilter} onChange={setFilter} />
  )

  if (projects?.length === 0) {
    return (
      <Empty>
        <p className="mb-3">Начните с проекта: подключите репозиторий или создайте новый — и ставьте задачи.</p>
        <Link href="/projects/new">
          <Button variant="primary">
            <Plus size={16} /> Проект
          </Button>
        </Link>
      </Empty>
    )
  }

  if (loaded && tasks!.length === 0 && feed.waiting === 0) {
    return (
      <div className="space-y-5">
        {chips}
        <Empty>Задач пока нет. Нажмите «＋ Задача» и опишите, что сделать, — дальше агенты сами.</Empty>
      </div>
    )
  }

  const settled = (s: Stack) => decided.includes(s.task.id)
  // The scout's ideas in one steady order, with the ones just answered still among them.
  const proposals = [...feed.you, ...feed.agents, ...feed.dropped]
    .filter((s) => s.task.status === 'proposed' || settled(s))
    .sort((a, b) => b.task.ticket_number - a.task.ticket_number)
  const agents = feed.agents.filter((s) => !settled(s))
  const dropped = feed.dropped.filter((s) => !settled(s))
  const done = feed.done.slice(0, allDone ? MORE : DONE_SHOWN)
  const paused = !!filter && byId.get(filter)?.enabled === false
  return (
    <div className="space-y-5">
      {chips}

      <ErrorNote error={error ?? open.error ?? closed.error} />

      <div className="grid gap-6 lg:grid-cols-3 lg:items-start">
        {/* In the order the owner would take them: ship, fix, check, answer — the scout's ideas can wait. */}
        <Section title="Ждут вас" count={feed.waiting}>
          {shipments('ready')}
          {feed.you.filter((s) => s.task.status !== 'proposed' && !settled(s)).map(card)}
          {feed.chats.map((c) => (
            <ChatCard key={c.id} chat={c} project={mixed ? byId.get(c.project_id ?? '')?.name : undefined} onOpen={() => setChat(c)} />
          ))}
          {proposals.map(card)}
          {loaded && feed.waiting === 0 && proposals.length === 0 && (
            <Empty>{paused ? 'Ничего не ждёт. Проект на паузе: его задачи агенты не берут.' : 'Ничего не ждёт — всё идёт само'}</Empty>
          )}
        </Section>

        <Section title="В работе" count={agents.length}>
          {shipments('releasing')}
          {agents.map(card)}
          {loaded && agents.length === 0 && <Empty>Агенты свободны. Что сделать дальше — кнопка «Задача».</Empty>}
        </Section>

        {(feed.done.length > 0 || dropped.length > 0) && (
          <Section title="Готово">
            {done.map(card)}
            {!allDone && feed.done.length > done.length && <More onClick={() => setAllDone(true)}>Показать ещё</More>}
            {/* Out of the way, and still there to bring back. */}
            {dropped.length > 0 && (
              <More onClick={() => setShowDropped(!showDropped)}>
                {showDropped ? 'Скрыть отменённые' : `Отменённые и отклонённые · ${dropped.length}`}
              </More>
            )}
            {showDropped && dropped.slice(0, MORE).map(card)}
          </Section>
        )}
      </div>

      {chat && (
        <ChatSheet
          open
          onClose={() => setChat(null)}
          alone
          subject={chat.subject}
          subjectId={chat.subject_id ?? ''}
          openChat={chat.id}
          title="Чат"
          hint={PROJECT_CHAT_HINT}
          onChange={() => {
            chats.refresh()
            refreshTasks()
            recount()
          }}
        />
      )}
    </div>
  )
}

function More({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button onClick={onClick} className="w-full py-2.5 text-sm font-medium text-accent hover:opacity-80">
      {children}
    </button>
  )
}

function Section({ title, count, children }: { title: string; count?: number; children: React.ReactNode }) {
  return (
    <section className="min-w-0 space-y-2">
      <h2 className="flex items-center gap-2 px-1 text-sm font-semibold text-muted">
        {title}
        {!!count && <span className="rounded-full bg-surface-2 px-1.5 text-xs font-medium">{count}</span>}
      </h2>
      {children}
    </section>
  )
}

/** A chat where the agent proposed something: what it proposes; opens the chat, where the answer is given. */
function ChatCard({ chat: c, project, onOpen }: { chat: Chat; project?: string; onOpen: () => void }) {
  const proposal = c.messages.flatMap((m) => m.proposals).find((p) => p.state === 'pending')
  return (
    <button
      onClick={onOpen}
      className="block w-full rounded-2xl border border-line bg-surface p-3 text-left transition hover:border-accent/50 active:opacity-70"
    >
      <div className="mb-1 flex items-center gap-2 text-xs text-muted">
        <MessageCircleQuestion size={13} className="shrink-0" />
        <span className="min-w-0 truncate">
          {project && `${project} · `}
          {c.subject === 'task' ? c.title : 'чат о проекте'}
        </span>
        <span className="ml-auto shrink-0">{ago(c.updated_at)}</span>
      </div>
      <div className="line-clamp-3 text-[15px] font-medium leading-snug">{proposal?.title || c.question}</div>
      {proposal?.description && <p className="mt-1 line-clamp-2 break-words text-sm text-muted">{proposal.description}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Badge tone="act">Агент предлагает{proposal && `: ${proposal.label.toLowerCase()}`}</Badge>
        <span className="ml-auto text-sm font-medium text-accent">Ответить в чате →</span>
      </div>
    </button>
  )
}

/** A project whose stage is checked and can go to prod, or is on its way there; leads to the project, where the release is. */
function ShipmentRow({ shipment: s }: { shipment: Shipment }) {
  const tasks = `${s.onStage} ${plural(s.onStage, ['задача', 'задачи', 'задач'])}`
  const releasing = s.state === 'releasing'
  return (
    <Link href={`/projects/${s.project.id}`} className="block">
      <Card className={`flex items-center gap-3 p-3 transition hover:border-accent/50 ${releasing ? '' : 'border-accent/40 bg-accent/5'}`}>
        {releasing ? <Loader2 size={18} className="shrink-0 animate-spin text-muted" /> : <Rocket size={18} className="shrink-0 text-accent" />}
        <div className="min-w-0 flex-1">
          <div className="truncate text-[15px] font-medium">{s.project.name}</div>
          <div className="text-sm text-muted">{releasing ? 'Релиз в прод: ждёт проверок' : `Всё проверено: ${tasks} на stage`}</div>
        </div>
        {!releasing && <span className="shrink-0 text-sm font-medium text-accent">К релизу →</span>}
      </Card>
    </Link>
  )
}
