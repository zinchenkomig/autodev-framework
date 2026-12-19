'use client'

import {
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  Clock,
  ExternalLink,
  Eye,
  Globe,
  ListTodo,
  Loader2,
  MessageCircleQuestion,
  Pause,
  Play,
  Plus,
  Rocket,
  Settings,
  XCircle,
} from 'lucide-react'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import { useState } from 'react'
import { AutopilotCard } from '@/components/AutopilotCard'
import { ProjectChatSheet } from '@/components/Chat'
import { Markdown } from '@/components/Markdown'
import { ScenariosCard } from '@/components/ScenariosCard'
import { ScoutCard } from '@/components/ScoutCard'
import { useShell } from '@/components/Shell'
import { TaskCard } from '@/components/TaskCard'
import { Badge, Button, Card, ErrorNote } from '@/components/ui'
import { api, type Project, type Release } from '@/lib/api'
import { buildFeed, onStage } from '@/lib/feed'
import { dateTime, plural } from '@/lib/format'
import { usePoll } from '@/lib/hooks'

/** How many versions show before «Показать все». */
const RELEASES_SHOWN = 3

/** A project: its tasks and whether agents take them, the release, the scout and the autopilot, its versions. */
export default function ProjectPage() {
  const { id } = useParams<{ id: string }>()
  const { setFilter, newTask, refresh: refreshShell } = useShell()
  const project = usePoll(() => api.project(id), 15000, [id])
  const releases = usePoll(() => api.releases(id), 8000, [id])
  const tasks = usePoll(() => api.tasks(id), 10000, [id])
  const chats = usePoll(() => api.pendingChats(id), 30000, [id])
  const [discussing, setDiscussing] = useState(false)
  const [allReleases, setAllReleases] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const p = project.data
  if (project.error && !p) return <ErrorNote error={project.error} />
  if (!p) return <Loader2 className="mx-auto mt-16 animate-spin text-muted" />

  const landed = onStage(tasks.data ?? [])
  const pending = releases.data?.find((r) => r.status === 'pending')
  const past = (releases.data ?? []).filter((r) => r.id !== pending?.id)
  const unchecked = landed.filter((s) => !s.task.verified_at).length
  // The same count as on the home screen narrowed to this project.
  const feed = buildFeed(tasks.data ?? [], [p], releases.data ?? [], chats.data ?? [])

  async function setEnabled(enabled: boolean) {
    setBusy(true)
    setError(null)
    try {
      await api.patchProject(id, { enabled })
      await Promise.all([project.refresh(), refreshShell()])
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function release() {
    const warning = unchecked ? `\n\nНе проверено на stage: ${unchecked}.` : ''
    if (!confirm(`Выкатить ${p!.name} в прод (${p!.base_branch} → ${p!.prod_branch})?${warning}`)) return
    setBusy(true)
    setError(null)
    try {
      await api.release(p!.id)
      await releases.refresh()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <Link href="/projects" className="inline-flex items-center gap-1 text-sm text-muted hover:text-fg">
        <ArrowLeft size={16} /> Проекты
      </Link>

      <div className="space-y-3">
        <h1 className="text-xl font-semibold">{p.name}</h1>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="primary" onClick={newTask}>
            <Plus size={15} /> Задача
          </Button>
          {p.stage_url && (
            <a href={p.stage_url} target="_blank" rel="noreferrer">
              <Button size="sm">
                <Globe size={15} /> Открыть stage
              </Button>
            </a>
          )}
          <Button size="sm" onClick={() => setDiscussing(true)}>
            <MessageCircleQuestion size={15} /> Чат
          </Button>
        </div>
      </div>

      <Card className="divide-y divide-line">
        {/* The project's tasks are the home screen narrowed to it. */}
        <Link href="/" onClick={() => setFilter(p.id)} className="flex items-center gap-3 rounded-t-2xl p-4 hover:bg-surface-2">
          <ListTodo size={18} className="shrink-0 text-accent" />
          <div className="min-w-0 flex-1">
            <div className="font-semibold">Задачи</div>
            <div className="text-sm text-muted">
              ждут вас {feed.waiting} · в работе {feed.agents.length} · готово {feed.done.length}
            </div>
          </div>
          <ChevronRight size={18} className="shrink-0 text-muted" />
        </Link>
        <div className="flex items-center gap-3 p-4">
          <div className="min-w-0 flex-1 text-sm">
            {p.enabled ? (
              'Агенты берут задачи проекта'
            ) : (
              <>
                <Badge tone="warn">на паузе</Badge> Агенты не берут задачи проекта: они ждут.
              </>
            )}
          </div>
          <Button size="sm" variant={p.enabled ? 'secondary' : 'primary'} disabled={busy} onClick={() => setEnabled(!p.enabled)}>
            {p.enabled ? <Pause size={15} /> : <Play size={15} />}
            {p.enabled ? 'Пауза' : 'Возобновить'}
          </Button>
        </div>
        <Link href={`/projects/${p.id}/settings`} className="flex items-center gap-3 rounded-b-2xl p-4 hover:bg-surface-2">
          <Settings size={18} className="shrink-0 text-muted" />
          <div className="min-w-0 flex-1">
            <div className="font-semibold">Настройки</div>
            <div className="truncate text-sm text-muted">идея и принципы продукта, агенты, репозиторий</div>
          </div>
          <ChevronRight size={18} className="shrink-0 text-muted" />
        </Link>
      </Card>

      <Card className="space-y-3 p-4">
        <div className="flex items-center gap-2">
          <Rocket size={18} className="text-accent" />
          <span className="font-semibold">Релиз в прод</span>
        </div>
        {pending ? (
          <ReleaseRow release={pending} project={p} onOpen={project.refresh} />
        ) : (
          <>
            <p className="text-sm text-muted">
              {landed.length
                ? `На stage ${landed.length} ${plural(landed.length, ['невыпущенная задача', 'невыпущенные задачи', 'невыпущенных задач'])}. Открою PR ${p.base_branch} → ${p.prod_branch} и смержу их, когда пройдут проверки.`
                : `Новых задач на stage нет. Релиз всё равно можно сделать, если в ${p.base_branch} есть изменения.`}
            </p>
            {unchecked > 0 && (
              <p className="text-sm text-warn">
                Вы ещё не проверили {unchecked} из {landed.length} — они ниже.
              </p>
            )}
            <Button variant={landed.length && !unchecked ? 'primary' : 'secondary'} onClick={release} disabled={busy}>
              <Rocket size={16} /> {busy ? 'Открываю PR…' : 'Выкатить в прод'}
            </Button>
          </>
        )}
        <ErrorNote error={error} />
      </Card>

      {landed.length > 0 && (
        <section className="space-y-2">
          <h2 className="px-1 text-sm font-semibold text-muted">Попадут в релиз</h2>
          {landed.map((s) => (
            <TaskCard key={s.task.id} task={s.task} followUps={s.followUps} />
          ))}
        </section>
      )}

      <ScenariosCard project={p} />
      <ScoutCard project={p} onChange={project.refresh} />
      <AutopilotCard project={p} releasing={!!pending} onChange={project.refresh} />

      {past.length > 0 && (
        <section className="space-y-2">
          <h2 className="px-1 text-sm font-semibold text-muted">Версии</h2>
          {past.slice(0, allReleases ? undefined : RELEASES_SHOWN).map((r) => (
            <Card key={r.id} className="p-3">
              <ReleaseRow release={r} project={p} onOpen={project.refresh} />
            </Card>
          ))}
          {!allReleases && past.length > RELEASES_SHOWN && (
            <button onClick={() => setAllReleases(true)} className="w-full py-1 text-sm font-medium text-accent hover:opacity-80">
              Показать все · {past.length}
            </button>
          )}
        </section>
      )}

      <ProjectChatSheet open={discussing} onClose={() => setDiscussing(false)} projectId={p.id} onChange={tasks.refresh} />
    </div>
  )
}

/** A release: on its way to prod, failed, or a version that can be opened side by side. */
function ReleaseRow({ release, project, onOpen }: { release: Release; project: Project; onOpen: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const icon =
    release.status === 'deployed' ? (
      <CheckCircle2 size={16} className="text-ok" />
    ) : release.status === 'failed' ? (
      <XCircle size={16} className="text-bad" />
    ) : (
      <Clock size={16} className="text-warn" />
    )
  const open = project.preview?.version === release.version
  const count = release.tasks.length

  async function openVersion() {
    setBusy(true)
    setError(null)
    try {
      await api.openVersion(project.id, release.id)
      await onOpen()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {icon}
        <span className="font-mono text-sm font-medium">{release.version}</span>
        <Badge tone={release.status === 'deployed' ? 'ok' : release.status === 'failed' ? 'bad' : 'warn'}>
          {release.status === 'deployed' ? 'в проде' : release.status === 'failed' ? 'ошибка' : 'жду проверок'}
        </Badge>
        {release.created_by === 'autopilot' && <Badge>автопилот</Badge>}
        <span className="ml-auto text-xs text-muted">{dateTime(release.production_deployed_at ?? release.created_at)}</span>
      </div>
      <div className="flex flex-wrap gap-2">
        {release.release_prs.map((pr) => (
          <a
            key={pr.pr_url}
            href={pr.pr_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg"
          >
            {pr.merged ? <CheckCircle2 size={12} className="text-ok" /> : <Clock size={12} />}
            {pr.repo.split('/')[1]}#{pr.pr_number}
            <ExternalLink size={11} />
          </a>
        ))}
      </div>
      {release.error && <ErrorNote error={release.error} />}
      {release.changelog && <Markdown text={release.changelog} className="text-sm" />}
      {release.release_notes && (
        <details className="text-xs text-muted">
          <summary className="cursor-pointer py-1">
            {count ? `${count} ${plural(count, ['задача', 'задачи', 'задач'])}` : 'Что вошло'}
          </summary>
          <pre className="whitespace-pre-wrap font-sans leading-relaxed">{release.release_notes}</pre>
        </details>
      )}
      {release.status === 'deployed' && project.preview_url && (
        <div className="flex flex-wrap items-center gap-2">
          {open ? (
            <>
              <Badge tone="ok">Открыта</Badge>
              <a
                href={project.preview_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex min-w-0 items-center gap-1 text-sm font-medium text-accent hover:opacity-80"
              >
                <Globe size={14} className="shrink-0" />
                <span className="truncate">{project.preview_url.replace('https://', '')}</span>
              </a>
            </>
          ) : (
            <Button size="sm" onClick={openVersion} disabled={busy}>
              {busy ? <Loader2 size={15} className="animate-spin" /> : <Eye size={15} />} Открыть
            </Button>
          )}
        </div>
      )}
      <ErrorNote error={error} />
    </div>
  )
}
