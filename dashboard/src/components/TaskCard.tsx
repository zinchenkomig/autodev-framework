import { CornerDownRight, Loader2, Wrench } from 'lucide-react'
import Link from 'next/link'
import type { Project, Task } from '@/lib/api'
import { FIX_KIND, PRIORITY, SCOUT_KIND, ago, cx, plural } from '@/lib/format'
import { standing } from '@/lib/standing'
import { Badge } from './ui'

/**
 * A task in a list: its title, where it stands and the one detail that matters there.
 * followUps, active: the main task's follow-ups stacked into its card (see lib/stack).
 * children: what the owner can decide right in the list, under the card.
 */
export function TaskCard({
  task,
  project,
  mixed,
  followUps = [],
  active = null,
  highlight,
  children,
}: {
  task: Task
  project?: Project
  /** The list mixes projects: say which one the task is in. */
  mixed?: boolean
  followUps?: Task[]
  active?: Task | null
  highlight?: boolean
  children?: React.ReactNode
}) {
  // A follow-up in the works speaks for the card: its status, fix round and error.
  const shown = active ?? task
  const s = standing(shown, task)
  const failed = shown.status === 'failed'
  const detail = failed ? shown.error : task.status === 'proposed' ? task.scout?.evidence || task.description : null
  const checked = task.plan_checked.length
  return (
    <div
      id={`task-${task.id}`}
      className={cx(
        'rounded-2xl border bg-surface transition hover:border-accent/50',
        failed ? 'border-bad/40' : 'border-line',
        highlight && 'ring-2 ring-accent',
      )}
    >
      <Link href={`/tasks/${task.id}`} className="block p-3 active:opacity-70">
        <div className="mb-1 flex items-center gap-2 text-xs text-muted">
          <span className="min-w-0 truncate">
            {mixed && project && `${project.name} · `}#{task.ticket_number}
          </span>
          <span className="ml-auto shrink-0">{ago(shown.status_changed_at)}</span>
        </div>
        {task.parent && (
          <div className="mb-1 flex min-w-0 items-center gap-1 text-xs text-muted">
            <CornerDownRight size={12} className="shrink-0" />
            <span className="truncate">
              #{task.parent.ticket_number} {task.parent.title}
            </span>
          </div>
        )}
        <div className="line-clamp-3 text-[15px] font-medium leading-snug">{task.title}</div>
        {detail && <p className={cx('mt-1 break-words text-sm', failed ? 'line-clamp-3 text-bad' : 'line-clamp-2 text-muted')}>{detail}</p>}
        {active && (
          <div className="mt-1 flex min-w-0 items-center gap-1 text-xs text-muted">
            <Wrench size={12} className="shrink-0" />
            <span className="truncate">
              доработка #{active.ticket_number}
              {followUps.length > 1 && ` · всего ${followUps.length}`}
            </span>
          </div>
        )}
        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
          <Badge tone={s.tone}>
            {s.live && <Loader2 size={12} className="animate-spin" />}
            {s.label}
          </Badge>
          {task.scout?.kind && shown.status === 'proposed' && <Badge>{SCOUT_KIND[task.scout.kind]}</Badge>}
          {shown.status === 'queued' && shown.pending_fix && <Badge tone="warn">{FIX_KIND[shown.pending_fix] ?? shown.pending_fix}</Badge>}
          {/* Nobody will take it until the project is switched back on. */}
          {shown.status === 'queued' && project && !project.enabled && <Badge tone="warn">проект на паузе</Badge>}
          {(task.priority === 'critical' || task.priority === 'high') && (
            <Badge tone={task.priority === 'critical' ? 'bad' : 'warn'}>{PRIORITY[task.priority]}</Badge>
          )}
          {shown.status === 'on_stage' && task.qa && !task.qa.ok && !task.qa.skipped && <Badge tone="bad">автопроверка: проблемы</Badge>}
          {s.turn === 'you' && shown.status === 'on_stage' && checked > 0 && (
            <span>
              проверено {checked} из {task.test_plan.length}
            </span>
          )}
          {!active && followUps.length > 0 && (
            <span>
              {followUps.length} {plural(followUps.length, ['доработка', 'доработки', 'доработок'])}
            </span>
          )}
        </div>
      </Link>
      {children && <div className="flex flex-wrap gap-2 border-t border-line p-2">{children}</div>}
    </div>
  )
}
