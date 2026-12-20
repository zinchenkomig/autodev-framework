'use client'

import { useState } from 'react'
import type { NewRepo, ProjectInput, Repo } from '@/lib/api'
import { cx } from '@/lib/format'
import { ClaudePicker } from './ClaudePicker'
import { Button, ErrorNote, Field, inputClass } from './ui'

export const EMPTY_PROJECT: ProjectInput = {
  id: '',
  name: '',
  repos: [{ name: '' }],
  base_branch: 'stage',
  prod_branch: 'main',
  stage_url: null,
  smoke_paths: [],
  instructions: null,
  pm: true,
  idea: null,
  principles: null,
  scout: 'off',
  stage_limit: 10,
  model: null,
  effort: null,
  max_parallel: 1,
  enabled: true,
}

const orNull = (v: string) => (v.trim() ? v.trim() : null)

const groupClass = 'rounded-2xl border border-line p-3'

const CYRILLIC: Record<string, string> = {
  а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o',
  п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'sch', ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya',
}

/** «Мои заметки» → "moi-zametki": a project id out of its name. */
function slug(name: string): string {
  const latin = [...name.toLowerCase()].map((c) => CYRILLIC[c] ?? c).join('')
  return latin.replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
}

export function ProjectForm({
  initial,
  isNew,
  onSubmit,
}: {
  initial: ProjectInput
  isNew: boolean
  onSubmit: (p: ProjectInput, newRepo?: NewRepo) => Promise<void>
}) {
  const [p, setP] = useState<ProjectInput>(initial)
  // A new project can start from an empty repo that the API creates on GitHub.
  const [newRepo, setNewRepo] = useState<NewRepo | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const set = <K extends keyof ProjectInput>(key: K, value: ProjectInput[K]) => setP((prev) => ({ ...prev, [key]: value }))
  // A new project's id follows its name until the owner types their own.
  const [ownId, setOwnId] = useState(false)
  const rename = (name: string) => setP((prev) => ({ ...prev, name, id: isNew && !ownId ? slug(name) : prev.id }))
  // One repo per project (several apps live in a monorepo); the API keeps it as a one-item list.
  const r = p.repos[0] ?? { name: '' }
  const setRepo = (patch: Partial<Repo>) => set('repos', [{ ...r, ...patch }])

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await onSubmit(
        {
          ...p,
          stage_limit: p.stage_limit || EMPTY_PROJECT.stage_limit,
          stage_url: orNull(p.stage_url ?? ''),
          model: orNull(p.model ?? ''),
          effort: orNull(p.effort ?? ''),
          idea: orNull(p.idea ?? ''),
          principles: orNull(p.principles ?? ''),
          instructions: orNull(p.instructions ?? ''),
          repos: [{ name: r.name.trim(), version_url: orNull(r.version_url ?? ''), setup: orNull(r.setup ?? '') }],
        },
        newRepo ?? undefined,
      )
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // Where the code lives and where it is looked at. A project started from scratch gets both
  // without asking, so there they fold away with the other things that have defaults.
  const where = (
    <>
      <Field
        label="Репозиторий"
        hint={
          newRepo
            ? 'Создадим на GitHub с ветками stage и прода. Можно оставить пустым или дать только имя — тогда в общей организации проектов, где stage и прод разворачиваются сами. Или owner/repo.'
            : 'Один на проект — несколько приложений держите в монорепо.'
        }
      >
        <input
          required={!newRepo}
          placeholder={newRepo ? p.id || 'имя репозитория' : 'owner/repo'}
          value={r.name}
          onChange={(e) => setRepo({ name: e.target.value })}
          className={inputClass}
        />
      </Field>
      {newRepo && (
        <label className="flex items-center gap-3">
          <input
            type="checkbox"
            checked={newRepo.private}
            onChange={(e) => setNewRepo({ ...newRepo, private: e.target.checked })}
            className="h-5 w-5 accent-[var(--accent)]"
          />
          <span className="text-sm">Приватный репозиторий</span>
        </label>
      )}

      <Field label="URL stage" hint={newRepo ? 'Можно оставить пустым: для проекта в общей организации подставим сами.' : undefined}>
        <input
          type="url"
          placeholder="https://stage.example.com"
          value={p.stage_url ?? ''}
          onChange={(e) => set('stage_url', e.target.value || null)}
          className={inputClass}
        />
      </Field>
    </>
  )

  return (
    <form onSubmit={submit} className="space-y-5">
      {isNew && (
        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="С чего начать">
          {[
            { label: 'Подключить репозиторий', value: null },
            { label: 'Создать с нуля', value: { private: true, brief: '', game: false } },
            { label: 'Создать игру', value: { private: true, brief: '', game: true } },
          ].map((mode) => {
            const chosen = (newRepo !== null) === (mode.value !== null) && newRepo?.game === mode.value?.game
            return (
              <button
                key={mode.label}
                type="button"
                role="radio"
                aria-checked={chosen}
                // What is typed already stays when the owner changes their mind about the kind.
                onClick={() => setNewRepo(mode.value && { ...mode.value, ...(newRepo && { private: newRepo.private, brief: newRepo.brief }) })}
                className={cx(
                  'rounded-full border px-3 py-1.5 text-sm',
                  chosen ? 'border-accent bg-accent text-accent-fg' : 'border-line bg-surface text-muted',
                )}
              >
                {mode.label}
              </button>
            )
          })}
        </div>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Название">
          <input required value={p.name} onChange={(e) => rename(e.target.value)} className={inputClass} />
        </Field>
        {isNew && (
          <Field label="Идентификатор" hint="Короткое имя латиницей для адресов и команд. Подставляется из названия.">
            <input
              required
              pattern="[a-z0-9][a-z0-9\-]*"
              value={p.id}
              onChange={(e) => {
                setOwnId(true)
                set('id', e.target.value.toLowerCase())
              }}
              className={inputClass}
            />
          </Field>
        )}
      </div>

      {newRepo && (
        <Field
          label={newRepo.game ? 'Идея игры' : 'Идея продукта'}
          hint={
            newRepo.game
              ? 'Один абзац: что делает игрок и чем это интересно. Она же станет первой задачей: агент соберёт на Godot играбельный прототип из простых фигур и выложит на stage — ссылка откроется в браузере телефона.'
              : 'Что это и для кого, своими словами. Она же станет первой задачей: агент выберет стек и заложит каркас — код, тесты, CI, CLAUDE.md.'
          }
        >
          <textarea
            rows={5}
            placeholder={
              newRepo.game
                ? 'Раннер: квадрат бежит сам, касание — прыжок через препятствия. Скорость растёт, счёт — сколько пробежал.'
                : 'Сервис заметок с тегами и поиском. Бэкенд на FastAPI, фронт на Next.js.'
            }
            value={newRepo.brief}
            onChange={(e) => setNewRepo({ ...newRepo, brief: e.target.value })}
            className={inputClass}
          />
        </Field>
      )}

      {!newRepo && where}

      {!newRepo && (
        <Field
          label="Идея продукта"
          hint="Что это и для кого, своими словами. Скаут сверяет с ней продукт: чего не хватает и что лишнее. PM держит задачи в её рамках."
        >
          <textarea
            rows={4}
            value={p.idea ?? ''}
            onChange={(e) => set('idea', e.target.value || null)}
            placeholder="Учу слова карточками по 5 минут в день: добавил список — и сразу учишь, без настроек."
            className={inputClass}
          />
        </Field>
      )}

      <Field
        label="Принципы продукта"
        hint="Необязательно. Чего вы ждёте без напоминаний: агенты учитывают это в каждой задаче. Из чата по задаче принцип добавляется кнопкой «Запомнить»."
      >
        <textarea
          rows={4}
          value={p.principles ?? ''}
          onChange={(e) => set('principles', e.target.value || null)}
          placeholder={'- Подписи и иконки совпадают с тем, что реально происходит\n- Меньше настроек и переходов, очевидное поведение по умолчанию'}
          className={inputClass}
        />
      </Field>

      {/* What a project rarely needs changed: the defaults work. */}
      <details className={groupClass}>
        <summary className="cursor-pointer text-sm font-medium">
          Агенты <span className="font-normal text-muted">· PM, модель, лимиты</span>
        </summary>
        <div className="mt-4 space-y-4">
          <label className="flex items-start gap-3">
            <input type="checkbox" checked={p.pm} onChange={(e) => set('pm', e.target.checked)} className="mt-0.5 h-5 w-5 shrink-0 accent-[var(--accent)]" />
            <span className="text-sm">
              PM продумывает задачи перед разработкой
              <span className="block text-muted">Значение по умолчанию для новых задач; у задачи можно выключить.</span>
            </span>
          </label>
          <div className="space-y-1.5">
            <ClaudePicker
              model={p.model ?? ''}
              effort={p.effort ?? ''}
              onChange={(pick) => setP((prev) => ({ ...prev, model: pick.model || null, effort: pick.effort || null }))}
              inherit={{ model: 'По умолчанию', effort: 'По умолчанию' }}
            />
            <span className="block text-xs text-muted">Для всех агентов проекта; у задачи можно выбрать другие.</span>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Задач параллельно">
              <input
                type="number"
                min={1}
                max={10}
                value={p.max_parallel}
                onChange={(e) => set('max_parallel', Number(e.target.value) || 1)}
                className={inputClass}
              />
            </Field>
            <Field label="Лимит задач на stage" hint="Вместе с доработками, задачами в работе и предложениями. Дальше скаут ждёт релиза; ваши задачи лимит не держит.">
              <input
                type="number"
                min={1}
                max={100}
                value={p.stage_limit || ''}
                onChange={(e) => set('stage_limit', Number(e.target.value))}
                className={inputClass}
              />
            </Field>
          </div>
          <Field label="Инструкции для агента" hint="Дополнение к CLAUDE.md репозитория.">
            <textarea
              rows={4}
              value={p.instructions ?? ''}
              onChange={(e) => set('instructions', e.target.value || null)}
              className={inputClass}
            />
          </Field>
        </div>
      </details>

      <details className={groupClass}>
        <summary className="cursor-pointer text-sm font-medium">
          {newRepo ? 'Репозиторий и деплой' : 'Ветки и деплой'}{' '}
          <span className="font-normal text-muted">
            · {newRepo ? 'создадим сами' : `${p.base_branch} → ${p.prod_branch}`}
          </span>
        </summary>
        <div className="mt-4 space-y-4">
          {newRepo && where}
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Ветка stage">
              <input required value={p.base_branch} onChange={(e) => set('base_branch', e.target.value)} className={inputClass} />
            </Field>
            <Field label="Ветка прода">
              <input required value={p.prod_branch} onChange={(e) => set('prod_branch', e.target.value)} className={inputClass} />
            </Field>
          </div>
          {!newRepo && (
            <>
              <Field label="URL версии на stage" hint="Отдаёт SHA задеплоенного коммита. Без него ждём успешных workflow на stage.">
                <input
                  placeholder="https://stage.example.com/api/version"
                  value={r.version_url ?? ''}
                  onChange={(e) => setRepo({ version_url: e.target.value })}
                  className={inputClass}
                />
              </Field>
              <Field label="Setup-скрипт" hint="Выполняется в свежем чекауте до старта агента (кодген и т.п.).">
                <textarea
                  rows={2}
                  value={r.setup ?? ''}
                  onChange={(e) => setRepo({ setup: e.target.value })}
                  className={`${inputClass} font-mono text-sm`}
                />
              </Field>
            </>
          )}
        </div>
      </details>

      <ErrorNote error={error} />
      {/* In view all the way down the form: nothing here applies until it is pressed. */}
      <div className="sticky bottom-[calc(3.6rem+env(safe-area-inset-bottom))] z-10 -mx-4 border-t border-line bg-surface/95 px-4 py-2 backdrop-blur sm:bottom-0">
        <Button type="submit" variant="primary" disabled={busy} className="w-full sm:w-auto">
          {busy ? 'Сохраняю…' : isNew ? 'Создать проект' : 'Сохранить'}
        </Button>
      </div>
    </form>
  )
}
