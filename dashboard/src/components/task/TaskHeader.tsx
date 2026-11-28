import { CornerDownRight, Loader2 } from 'lucide-react'
import Link from 'next/link'
import { Badge } from '@/components/ui'
import type { Project, Task } from '@/lib/api'
import { EFFORTS, FIX_KIND, MODELS, PRIORITY, STATUS, ago, plural } from '@/lib/format'
import type { Standing } from '@/lib/standing'

/** Where the task lives, its title, where it stands (`standing`) and its marks; for a follow-up, its main task. */
export function TaskHeader({ task: t, project, standing: s }: { task: Task; project?: Project; standing: Standing }) {
  const paused = t.status === 'queued' && !!project && !project.enabled
  // A follow-up on stage is checked in its main task: the page says so in the plan's place.
  const hint = paused
    ? 'Проект на паузе: агент возьмёт задачу, когда вы возобновите его на странице проекта.'
    : t.parent && t.status === 'on_stage'
      ? undefined
      : s.hint
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-1.5 text-sm text-muted">
        {project && (
          <>
            <Link href={`/projects/${project.id}`} className="hover:text-fg">
              {project.name}
            </Link>
            <span>·</span>
          </>
        )}
        <span>#{t.ticket_number}</span>
      </div>
      <h1 className="text-xl font-semibold leading-snug sm:text-2xl">{t.title}</h1>
      <div className="flex flex-wrap items-center gap-2 text-sm text-muted">
        <Badge tone={s.tone}>
          {s.live && <Loader2 size={12} className="animate-spin" />}
          {s.label}
        </Badge>
        {t.pending_fix && t.status === 'queued' && <Badge tone="warn">{FIX_KIND[t.pending_fix] ?? t.pending_fix}</Badge>}
        {paused && <Badge tone="warn">проект на паузе</Badge>}
        {t.priority !== 'normal' && <Badge tone={t.priority === 'low' ? 'neutral' : 'warn'}>{PRIORITY[t.priority]}</Badge>}
        {t.model && <Badge>{MODELS[t.model] ?? t.model}</Badge>}
        {t.effort && <Badge>усилие: {EFFORTS[t.effort]?.toLowerCase() ?? t.effort}</Badge>}
        <span>{ago(t.status_changed_at)}</span>
        {t.attempts > 0 && (
          <span>
            · агент чинил {t.attempts} {plural(t.attempts, ['раз', 'раза', 'раз'])}
          </span>
        )}
      </div>
      {hint && <p className="text-sm text-muted">{hint}</p>}
      {t.parent && (
        <Link href={`/tasks/${t.parent.id}`} className="flex min-w-0 items-center gap-1.5 text-sm text-muted hover:text-fg">
          <CornerDownRight size={14} className="shrink-0" />
          <span className="shrink-0">Основная задача</span>
          <span className="truncate font-medium">
            #{t.parent.ticket_number} {t.parent.title}
          </span>
          <Badge tone={STATUS[t.parent.status].tone} className="shrink-0 whitespace-nowrap">
            {STATUS[t.parent.status].label}
          </Badge>
        </Link>
      )}
    </div>
  )
}
