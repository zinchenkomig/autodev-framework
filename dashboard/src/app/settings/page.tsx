'use client'

import { Cpu, LogOut, Pause, Play, Send } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Select } from '@/components/ClaudePicker'
import { Badge, Button, Card, ErrorNote, Field, inputClass } from '@/components/ui'
import { api, type ClaudeModels, type TelegramSettings } from '@/lib/api'
import { EFFORTS, MODELS, ago } from '@/lib/format'
import { usePoll } from '@/lib/hooks'

export default function SettingsPage() {
  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <h1 className="text-xl font-semibold">Настройки</h1>
      <WorkerCard />
      <ModelsCard />
      <TelegramCard />
      <InstallHint />
      {/* The session cookie lives a year; this ends it on this device. */}
      <form method="post" action="/api/auth/logout">
        <Button type="submit" variant="ghost" className="text-muted">
          <LogOut size={16} /> Выйти
        </Button>
      </form>
    </div>
  )
}

function WorkerCard() {
  const status = usePoll(api.status, 5000)
  const [error, setError] = useState<string | null>(null)
  const s = status.data
  return (
    <Card className="space-y-3 p-4">
      <div className="font-semibold">Агенты</div>
      {s && (
        <>
          <div className="text-sm text-muted">
            {s.worker_online ? 'На связи' : 'Не на связи'}
            {s.worker_last_seen && ` · последний сигнал ${ago(s.worker_last_seen)}`}
          </div>
          <div className="space-y-1">
            {s.slots.map((slot) => (
              <div key={slot.id} className="flex items-center gap-2 text-sm">
                <span className={`h-2 w-2 rounded-full ${slot.status === 'working' ? 'bg-ok' : 'bg-surface-2 ring-1 ring-line'}`} />
                <span className="shrink-0 text-muted">Агент {slot.id.split('-').pop()}</span>
                <span className="truncate">{slot.task_title ? `#${slot.task_ticket} ${slot.task_title}` : 'свободен'}</span>
              </div>
            ))}
          </div>
          <Button
            variant={s.developers_enabled ? 'secondary' : 'primary'}
            onClick={async () => {
              try {
                await api.toggleDevelopers()
                await status.refresh()
              } catch (e) {
                setError((e as Error).message)
              }
            }}
          >
            {s.developers_enabled ? (
              <>
                <Pause size={16} /> Поставить на паузу
              </>
            ) : (
              <>
                <Play size={16} /> Возобновить
              </>
            )}
          </Button>
          <p className="text-xs text-muted">На паузе агенты не берут новые задачи; начатые доделают.</p>
        </>
      )}
      <ErrorNote error={error ?? status.error} />
    </Card>
  )
}

/** The agents' roles in the order of a task's life; keys as in autodev/claude_models.py. */
const ROLES: { key: string; name: string }[] = [
  { key: 'pm', name: 'PM: ТЗ, оценка сложности, приёмка на stage' },
  { key: 'developer:simple', name: 'Разработчик — простая задача' },
  { key: 'developer:normal', name: 'Разработчик — обычная задача' },
  { key: 'developer:hard', name: 'Разработчик — сложная задача' },
  { key: 'reviewer', name: 'Код-ревью' },
  { key: 'scout', name: 'Скаут' },
  { key: 'chat', name: 'Чаты' },
]

function ModelsCard() {
  const [picks, setPicks] = useState<ClaudeModels | null>(null)
  const [saved, setSaved] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.claudeModels().then(setPicks, (e) => setError(e.message))
  }, [])

  async function save() {
    if (!picks) return
    setError(null)
    try {
      setPicks(await api.saveClaudeModels(picks))
      setSaved(true)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <Card className="space-y-4 p-4">
      <div className="flex items-center gap-2 font-semibold">
        <Cpu size={16} /> Модели агентов
      </div>
      <p className="text-sm text-muted">
        PM оценивает каждую задачу, и разработчик берёт модель под её сложность. Модель, выбранная в проекте или в задаче,
        важнее этих.
      </p>
      {picks && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2 text-xs text-muted">
            <span>Модель</span>
            <span>Усилие</span>
          </div>
          {ROLES.map((role) => {
            const pick = picks[role.key] ?? { model: '', effort: '' }
            const change = (field: 'model' | 'effort', value: string) => {
              setPicks({ ...picks, [role.key]: { ...pick, [field]: value } })
              setSaved(false)
            }
            return (
              <div key={role.key} className="space-y-1">
                <div className="text-sm font-medium">{role.name}</div>
                <div className="grid grid-cols-2 gap-2">
                  <Select value={pick.model} options={MODELS} inherit="Как в CLI" onChange={(v) => change('model', v)} />
                  <Select value={pick.effort} options={EFFORTS} inherit="Как в CLI" onChange={(v) => change('effort', v)} />
                </div>
              </div>
            )
          })}
        </div>
      )}
      {!saved && <Button onClick={save}>Сохранить</Button>}
      <ErrorNote error={error} />
    </Card>
  )
}

function TelegramCard() {
  const [form, setForm] = useState<TelegramSettings | null>(null)
  const [connected, setConnected] = useState(false) // a bot and a chat are saved
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.telegram().then(
      (saved) => {
        setForm(saved)
        setConnected(!!saved.bot_token && !!saved.owner_chat_id)
      },
      (e) => setNote({ ok: false, text: e.message }),
    )
  }, [])

  async function run(fn: () => Promise<string>) {
    setBusy(true)
    setNote(null)
    try {
      setNote({ ok: true, text: await fn() })
    } catch (e) {
      setNote({ ok: false, text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  if (!form) return null
  return (
    <Card className="space-y-4 p-4">
      <div className="flex items-center gap-2 font-semibold">
        <Send size={16} /> Telegram
        <Badge tone={connected ? 'ok' : 'neutral'}>{connected ? 'подключён' : 'не подключён'}</Badge>
      </div>
      <p className="text-sm text-muted">
        Бот присылает «на stage», ошибки и релизы, а обычное сообщение боту создаёт задачу.
      </p>
      <Field label="Токен бота" hint="от @BotFather; сохранённый токен показан маской">
        <input
          value={form.bot_token}
          onChange={(e) => setForm({ ...form, bot_token: e.target.value })}
          className={`${inputClass} font-mono text-sm`}
        />
      </Field>
      <Field label="Chat ID владельца" hint="напишите боту /start и нажмите «Найти»">
        <div className="flex gap-2">
          <input
            value={form.owner_chat_id}
            onChange={(e) => setForm({ ...form, owner_chat_id: e.target.value })}
            className={inputClass}
            inputMode="numeric"
          />
          <Button
            type="button"
            disabled={busy}
            onClick={() =>
              run(async () => {
                const r = await api.detectChat(form.bot_token)
                setForm({ ...form, owner_chat_id: r.chat_id })
                return `Нашёл чат ${r.name}`
              })
            }
          >
            Найти
          </Button>
        </div>
      </Field>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="primary"
          disabled={busy}
          onClick={() =>
            run(async () => {
              await api.saveTelegram(form)
              const hook = await api.setWebhook()
              setConnected(!!form.bot_token && !!form.owner_chat_id)
              return `Сохранено, вебхук: ${hook.webhook_url}`
            })
          }
        >
          Сохранить и подключить
        </Button>
        <Button
          disabled={busy}
          onClick={() =>
            run(async () => {
              const r = await api.testTelegram({ bot_token: form.bot_token, owner_chat_id: form.owner_chat_id })
              if (!r.success) throw new Error(r.message)
              return `${r.message}${r.bot_username ? ` (@${r.bot_username})` : ''}`
            })
          }
        >
          Тест
        </Button>
      </div>
      {note && (note.ok ? <div className="text-sm text-ok">{note.text}</div> : <ErrorNote error={note.text} />)}
    </Card>
  )
}

function InstallHint() {
  return (
    <Card className="space-y-1 p-4 text-sm text-muted">
      <div className="font-semibold text-fg">На главный экран</div>
      <p>iPhone: Safari → «Поделиться» → «На экран Домой». Android: Chrome → ⋮ → «Установить приложение».</p>
    </Card>
  )
}
