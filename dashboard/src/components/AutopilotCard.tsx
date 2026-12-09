'use client'

import { Bot, Square } from 'lucide-react'
import { useState } from 'react'
import { api, type Project } from '@/lib/api'
import { plural } from '@/lib/format'
import { Button, Card, ErrorNote, inputClass } from './ui'

/** The owner's usual run: enough to watch where the product goes without checking every step. */
const DEFAULT_RELEASES = 50

/** Autopilot: the scout, the developers and the releases go on without the owner, N releases in a row. */
export function AutopilotCard({
  project,
  releasing,
  onChange,
}: {
  project: Project
  releasing: boolean // a release is on its way to prod now
  onChange: () => Promise<unknown>
}) {
  const [releases, setReleases] = useState(String(DEFAULT_RELEASES))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const on = project.autopilot > 0
  const landed = project.task_counts.on_stage ?? 0
  const count = Number(releases)
  const valid = Number.isInteger(count) && count >= 1 && count <= 500

  async function set(n: number) {
    setBusy(true)
    setError(null)
    try {
      await api.setAutopilot(project.id, n)
      await onChange()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function start() {
    const what = `${count} ${plural(count, ['релиз', 'релиза', 'релизов'])}`
    if (!confirm(`Скаут будет сам находить задачи, а готовые пачки — уходить в прод без вашей проверки. Включить на ${what}?`)) return
    set(count)
  }

  return (
    <Card className="space-y-3 p-4">
      <div className="flex items-center gap-2">
        <Bot size={18} className="text-accent" />
        <span className="font-semibold">Автопилот</span>
      </div>
      {on ? (
        <>
          <p className="text-sm">
            Осталось релизов: <b>{project.autopilot}</b>
          </p>
          <p className="text-sm text-muted">
            {releasing
              ? 'Пачка уходит в прод.'
              : `Текущая пачка: на stage ${landed} из ${project.stage_limit}. Уйдёт в прод, когда наберётся или скауту станет нечего искать.`}
          </p>
          <Button onClick={() => set(0)} disabled={busy}>
            <Square size={15} /> Остановить
          </Button>
        </>
      ) : (
        <>
          <p className="text-sm text-muted">
            Скаут сам находит задачи, агенты их делают, а каждые {project.stage_limit} задач на stage уходят в прод без вашей
            проверки. Каждый релиз остаётся версией ниже — её можно открыть рядом и посмотреть.
          </p>
          <div className="flex items-end gap-2">
            <label className="block flex-1 space-y-1.5">
              <span className="text-sm font-medium">Сколько релизов</span>
              <input
                className={inputClass}
                type="number"
                inputMode="numeric"
                min={1}
                max={500}
                value={releases}
                onChange={(e) => setReleases(e.target.value)}
              />
            </label>
            <Button variant="primary" onClick={start} disabled={busy || !valid}>
              <Bot size={16} /> Включить
            </Button>
          </div>
        </>
      )}
      <ErrorNote error={error} />
    </Card>
  )
}
