'use client'

import { Loader2, Telescope } from 'lucide-react'
import { useState } from 'react'
import { api, type Project, type ScoutMode } from '@/lib/api'
import { ago, cx } from '@/lib/format'
import { Button, Card, ErrorNote } from './ui'

const MODES: { value: ScoutMode; label: string; hint: string }[] = [
  { value: 'off', label: 'Выключен', hint: 'Сам не ходит — только по кнопке ниже; что найдёт, предложит вам.' },
  { value: 'propose', label: 'Предлагает', hint: 'Когда проект простаивает, набирает предложения и присылает пачкой. В работу идёт только то, что вы примете.' },
  { value: 'auto', label: 'Сам в работу', hint: 'Всё, что нашёл, сразу идёт в разработку и на stage. Релиз в прод остаётся за вами.' },
]

/** The scout of a project: what it is, how much freedom it has, its last pass, a pass on demand. */
export function ScoutCard({ project, onChange }: { project: Project; onChange: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const run = project.scout_run
  const working = run?.state === 'requested' || run?.state === 'running'
  const load = project.stage_load ?? 0
  const full = load >= project.stage_limit

  async function act(request: () => Promise<unknown>) {
    setBusy(true)
    setError(null)
    try {
      await request()
      await onChange()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function setMode(mode: ScoutMode) {
    if (mode === project.scout) return
    if (mode === 'auto' && !confirm('Скаут будет сам отправлять в разработку всё, что найдёт. Включить?')) return
    act(() => api.patchProject(project.id, { scout: mode }))
  }

  return (
    <Card className="space-y-3 p-4">
      <div className="flex items-center gap-2">
        <Telescope size={18} className="text-accent" />
        <span className="font-semibold">Скаут</span>
      </div>
      <p className="text-sm text-muted">
        Сам проходит проект и ищет, что улучшить: баги, неудобства, чего не хватает идее продукта и что в нём лишнее.
      </p>
      <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Режим скаута">
        {MODES.map((mode) => (
          <button
            key={mode.value}
            role="radio"
            aria-checked={project.scout === mode.value}
            disabled={busy}
            onClick={() => setMode(mode.value)}
            className={cx(
              'rounded-full border px-3 py-1.5 text-sm',
              project.scout === mode.value ? 'border-accent bg-accent text-accent-fg' : 'border-line bg-surface text-muted',
            )}
          >
            {mode.label}
          </button>
        ))}
      </div>
      <p className="text-sm text-muted">
        {project.autopilot > 0
          ? 'Пока включён автопилот, скаут сам отправляет найденное в разработку и не ждёт между проходами.'
          : MODES.find((m) => m.value === project.scout)?.hint}
      </p>
      {run && !working && (
        <p className="text-sm">
          <span className={run.state === 'failed' ? 'text-bad' : 'text-muted'}>
            {run.state === 'failed' ? 'Последний проход не получился' : `Последний проход: нашёл ${run.found ?? 0}`} · {ago(run.at)}
          </span>
          {run.summary && <span className="block">{run.summary}</span>}
          {run.collecting && <span className="block text-muted">Собирает пачку предложений, продолжит сам.</span>}
        </p>
      )}
      <Button onClick={() => act(() => api.runScout(project.id))} disabled={busy || working || full}>
        {working ? <Loader2 size={16} className="animate-spin" /> : <Telescope size={16} />}
        {working ? (run?.state === 'running' ? 'Ищет…' : 'Скоро начнёт…') : 'Найти, что улучшить'}
      </Button>
      {full && (
        <p className="text-sm text-warn">
          Задач на stage, в работе и среди предложений уже {load} при лимите {project.stage_limit} — новые скаут начнёт искать после
          релиза.
        </p>
      )}
      <ErrorNote error={error} />
    </Card>
  )
}
