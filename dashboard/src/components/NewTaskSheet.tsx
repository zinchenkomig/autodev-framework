'use client'

import { useEffect, useState } from 'react'
import { api, type Priority, type Project, type Task } from '@/lib/api'
import { EFFORTS, MODELS, PRIORITY, enabledFirst } from '@/lib/format'
import { useStoredState } from '@/lib/hooks'
import { ClaudePicker, inheritLabel } from './ClaudePicker'
import { ProjectChips } from './ProjectChips'
import { Button, ErrorNote, Field, Sheet, inputClass } from './ui'

/**
 * What to do and in which project — that is the whole form. How the agents go about it
 * (priority, the PM, Claude's model and effort) has defaults and sits folded under «Параметры».
 */
export function NewTaskSheet({
  open,
  onClose,
  projects,
  defaultProject,
  onCreated,
  onDiscuss,
}: {
  open: boolean
  onClose: () => void
  projects: Project[]
  /** The project the owner is looking at; null: the one they last gave a task to, if any. */
  defaultProject: string | null
  onCreated: (task: Task) => void
  /** Talk it over before creating a task; `chatId` is the chat started with the typed text. */
  onDiscuss: (projectId: string, chatId: string | null) => void
}) {
  const [lastProject, setLastProject] = useStoredState('autodev.task.project', '')
  const [projectId, setProjectId] = useState('')
  const [text, setText] = useState('')
  const [priority, setPriority] = useState<Priority>('normal')
  const [pm, setPm] = useState(true)
  const [claude, setClaude] = useState({ model: '', effort: '' }) // '' — the project's
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Paused projects still accept tasks; they just wait until the project is enabled.
  const ordered = enabledFirst(projects)
  const known = (id: string | null) => (id && ordered.some((p) => p.id === id) ? id : null)
  // No guess among several projects, nor past a named one the list doesn't have yet:
  // a task sent to the wrong project is work done in the wrong repo.
  const pick = () => known(defaultProject) ?? (defaultProject ? '' : (known(lastProject) ?? (ordered.length === 1 ? ordered[0].id : '')))
  useEffect(() => {
    if (!open) return
    setError(null)
    setProjectId(pick())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])
  // The list of projects changed under an open sheet: a choice that is gone, or wasn't possible yet, is made again.
  const ids = ordered.map((p) => p.id).join()
  useEffect(() => {
    if (open) setProjectId((current) => known(current) ?? pick())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids])

  const project = ordered.find((p) => p.id === projectId)
  // Each project has its own default; switching the project brings it back.
  useEffect(() => {
    if (project) setPm(project.pm)
  }, [project?.id, project?.pm]) // eslint-disable-line react-hooks/exhaustive-deps

  /** Sends the typed text somewhere; clears the form once it is taken. */
  async function send(request: (project: Project, text: string) => Promise<void>) {
    if (!project) return
    setBusy(true)
    setError(null)
    try {
      await request(project, text.trim())
      setText('')
      setLastProject(project.id)
      onClose()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!text.trim()) return
    send(async (project, trimmed) => {
      // First line is the title, the rest is the description (like a commit message).
      const [first, ...rest] = trimmed.split('\n')
      const title = first.length > 140 ? `${first.slice(0, 137)}…` : first
      const description = [first.length > 140 ? first : '', rest.join('\n')].filter(Boolean).join('\n').trim()
      const task = await api.createTask({ title, description, project_id: project.id, priority, pm, model: claude.model || null, effort: claude.effort || null })
      setPriority('normal')
      setClaude({ model: '', effort: '' })
      onCreated(task)
    })
  }

  const discuss = () =>
    send(async (project, trimmed) => {
      const chat = trimmed ? await api.createChat('project', project.id, trimmed) : null
      onDiscuss(project.id, chat?.id ?? null)
    })

  // What differs from the defaults, so a folded «Параметры» still tells.
  const chosen = [
    priority !== 'normal' && PRIORITY[priority].toLowerCase(),
    project && pm !== project.pm && (pm ? 'с PM' : 'без PM'),
    claude.model && (MODELS[claude.model] ?? claude.model),
    claude.effort && `усилие: ${EFFORTS[claude.effort]?.toLowerCase() ?? claude.effort}`,
  ].filter(Boolean)

  return (
    <Sheet open={open} onClose={onClose} title="Новая задача">
      {ordered.length === 0 ? (
        <p className="text-sm text-muted">Сначала добавьте проект на вкладке «Проекты»: задачи ставятся проекту.</p>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <Field label="Что сделать" hint="Первая строка — заголовок, дальше — подробности.">
            <textarea
              autoFocus
              required
              rows={5}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={'Добавь поиск по имени на страницу пользователей\nПоиск без учёта регистра, с подсветкой совпадений'}
              className={inputClass}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit(e)
              }}
            />
          </Field>
          {(ordered.length > 1 || !project) && (
            <div className="space-y-1.5">
              <div className="text-sm font-medium">
                Проект{!project && <span className="font-normal text-warn"> — выберите, куда задача</span>}
              </div>
              <ProjectChips items={ordered.map((p) => ({ id: p.id, name: p.name }))} value={projectId} onChange={setProjectId} />
            </div>
          )}
          {project && !project.enabled && (
            <p className="text-sm text-warn">Проект на паузе — задача подождёт, пока его не включат.</p>
          )}
          <details className="rounded-2xl border border-line px-3 py-2.5">
            <summary className="cursor-pointer text-sm font-medium">
              Параметры <span className="font-normal text-muted">· {chosen.join(', ') || 'по умолчанию'}</span>
            </summary>
            <div className="space-y-4 pb-1 pt-3">
              <Field label="Приоритет">
                <select value={priority} onChange={(e) => setPriority(e.target.value as Priority)} className={inputClass}>
                  {(Object.keys(PRIORITY) as Priority[]).map((p) => (
                    <option key={p} value={p}>
                      {PRIORITY[p]}
                    </option>
                  ))}
                </select>
              </Field>
              <ClaudePicker
                model={claude.model}
                effort={claude.effort}
                onChange={setClaude}
                inherit={{
                  model: inheritLabel('Как в проекте', project?.model, MODELS),
                  effort: inheritLabel('Как в проекте', project?.effort, EFFORTS),
                }}
              />
              <label className="flex items-start gap-3">
                <input type="checkbox" checked={pm} onChange={(e) => setPm(e.target.checked)} className="mt-0.5 h-5 w-5 shrink-0 accent-[var(--accent)]" />
                <span className="text-sm">
                  PM продумает задачу
                  <span className="block text-muted">
                    Ответит на продуктовые вопросы до кода. Выключите для очевидной задачи или если хотите решить всё сами.
                  </span>
                </span>
              </label>
            </div>
          </details>
          <ErrorNote error={error} />
          {/* Stays in view however long the form above gets. */}
          <div className="sticky bottom-0 -mb-4 flex gap-2 bg-surface pb-4 pt-1">
            <Button
              type="button"
              disabled={busy || !project}
              onClick={discuss}
              className="flex-1"
              title="Посоветоваться с агентом в чате: задача появится, только когда вы её подтвердите"
            >
              Сначала обсудить
            </Button>
            <Button type="submit" variant="primary" disabled={busy || !text.trim() || !project} className="flex-1">
              {busy ? 'Создаю…' : 'В работу'}
            </Button>
          </div>
        </form>
      )}
    </Sheet>
  )
}
