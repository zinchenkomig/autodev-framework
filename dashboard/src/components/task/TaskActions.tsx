import {
  Ellipsis,
  ExternalLink,
  FileDiff,
  GitPullRequest,
  Globe,
  ListChecks,
  MessageCircleQuestion,
  MessageSquarePlus,
  RotateCw,
  Square,
  ToggleLeft,
  ToggleRight,
  Trash2,
} from 'lucide-react'
import { Button, Menu, menuItemClass } from '@/components/ui'
import { api, type Chat, type Project, type Task } from '@/lib/api'
import { canCancel, canDelete, canRetry, cx, feedbackKind, isMerged, notStarted } from '@/lib/format'
import { feedbackTitle } from './FeedbackSheet'
import { ProposalActions } from './ProposalActions'

/**
 * What the owner can do with the task; a button shows only when the API would take it.
 * In the row: the step the task waits for, a change to it, a chat about it and cancelling it.
 * The rest — its code, switches, deletion — is under «Ещё».
 */
export function TaskActions({
  task: t,
  project,
  followUps,
  chats,
  busy,
  stage,
  verdictBelow,
  act,
  onFeedback,
  onAsk,
  onRefreshPlan,
  onDelete,
}: {
  task: Task
  project?: Project
  followUps: Task[]
  /** The chats about this task. */
  chats: Chat[]
  busy: boolean
  /** The change is on stage or on its way there: the link to look at it. */
  stage: boolean
  /** «Доработать» stands next to «Проверено» under the page (see Verdict), not here. */
  verdictBelow: boolean
  /** Runs a request that returns the changed task and shows the result. */
  act: (request: () => Promise<Task>) => void
  onFeedback: () => void
  onAsk: () => void
  onRefreshPlan: () => void
  onDelete: () => void
}) {
  const merged = isMerged(t.status)
  const feedback = feedbackKind(t)
  const asked = chats.filter((c) => c.question).length
  const undecided = chats.some((c) => c.pending > 0)
  const prs = [t, ...followUps].filter((x) => x.pr_url)
  const pmSwitch = notStarted(t) && !t.brief
  const rebuild = merged && !t.parent && !t.plan_refreshing

  return (
    <div className="flex flex-wrap gap-2">
      {t.status === 'proposed' && <ProposalActions task={t} busy={busy} act={act} />}
      {canRetry(t.status) && (
        <Button size="sm" variant="primary" disabled={busy} onClick={() => act(() => api.retryTask(t.id))}>
          <RotateCw size={15} /> {t.status === 'failed' ? 'Повторить' : 'Вернуть в очередь'}
        </Button>
      )}
      {stage && project?.stage_url && (
        <a href={project.stage_url} target="_blank" rel="noreferrer">
          <Button size="sm" variant={verdictBelow ? 'primary' : 'secondary'}>
            <Globe size={15} /> Открыть stage
          </Button>
        </a>
      )}
      {feedback && !verdictBelow && (
        <Button size="sm" onClick={onFeedback}>
          <MessageSquarePlus size={15} /> {feedbackTitle(feedback)}
        </Button>
      )}
      <Button size="sm" onClick={onAsk}>
        <MessageCircleQuestion size={15} /> Чат{asked > 0 && <span className="text-muted">· {asked}</span>}
        {undecided && <span className="h-2 w-2 rounded-full bg-warn" title="Агент предложил действие, ждёт вашего решения" />}
      </Button>
      {canCancel(t.status) && (
        <Button size="sm" variant="danger" disabled={busy} onClick={() => confirm('Отменить задачу?') && act(() => api.cancelTask(t.id))}>
          <Square size={14} /> Отменить
        </Button>
      )}
      {(prs.length > 0 || pmSwitch || rebuild || canDelete(t.status)) && (
        <Menu
          label={
            <>
              <Ellipsis size={16} /> Ещё
            </>
          }
        >
          {prs.map((x) => (
            <a key={x.id} href={x.pr_url!} target="_blank" rel="noreferrer" role="menuitem" className={menuItemClass}>
              <GitPullRequest size={16} className="shrink-0 text-muted" />
              <span className="min-w-0 flex-1 truncate">
                PR #{x.pr_number}
                {prs.length > 1 && <span className="text-muted"> · {x.id === t.id ? 'эта задача' : x.title}</span>}
              </span>
              <ExternalLink size={12} className="shrink-0 text-muted" />
            </a>
          ))}
          {t.full_diff?.url && (
            <a href={t.full_diff.url} target="_blank" rel="noreferrer" role="menuitem" className={menuItemClass}>
              <FileDiff size={16} className="shrink-0 text-muted" />
              <span className="min-w-0 flex-1">Весь код одним сравнением · {t.full_diff.tasks} PR</span>
              <ExternalLink size={12} className="shrink-0 text-muted" />
            </a>
          )}
          {t.full_diff?.error && <p className="px-2.5 py-2 text-xs text-muted">Одним сравнением код не собрать: {t.full_diff.error}</p>}
          {pmSwitch && (
            <button
              role="menuitemcheckbox"
              aria-checked={t.pm}
              disabled={busy}
              className={menuItemClass}
              onClick={() => act(() => api.updateTask(t.id, { pm: !t.pm }))}
            >
              {t.pm ? <ToggleRight size={18} className="shrink-0 text-accent" /> : <ToggleLeft size={18} className="shrink-0 text-muted" />}
              <span>
                PM продумает задачу до кода
                <span className="block text-xs text-muted">Выключите для очевидной задачи или если хотите решить всё сами.</span>
              </span>
            </button>
          )}
          {rebuild && (
            <button role="menuitem" disabled={busy} className={menuItemClass} onClick={onRefreshPlan}>
              <ListChecks size={16} className="shrink-0 text-muted" />
              <span>
                Пересобрать план проверки
                <span className="block text-xs text-muted">Если шаги устарели или не сходятся с тем, что на stage.</span>
              </span>
            </button>
          )}
          {canDelete(t.status) && (
            <button
              role="menuitem"
              disabled={busy}
              className={cx(menuItemClass, 'text-bad')}
              onClick={() => confirm('Удалить задачу?') && onDelete()}
            >
              <Trash2 size={16} className="shrink-0" /> Удалить задачу
            </button>
          )}
        </Menu>
      )}
    </div>
  )
}
