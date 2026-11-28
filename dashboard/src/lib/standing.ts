import type { Task } from './api'
import { STATUS } from './format'

/** Whose move it is: the owner's, the agents', or nobody's — the task is finished. */
export type Turn = 'you' | 'agents' | 'done'

/** A task's status as the owner reads it: what to call it, its colour, whose move it is, what comes next. */
export interface Standing {
  turn: Turn
  label: string
  tone: string
  /** An agent is on it this minute. */
  live?: boolean
  /** What happens next, or what the owner can do — a line for the task page. */
  hint?: string
}

/**
 * Where *task* stands. On stage the status alone doesn't say whose move it is: the PM looks
 * first, open follow-ups change what there is to check, and a checked task only waits for a release.
 * For a card that stacks follow-ups, *task* is the one that decides (lib/stack) and *main* the
 * main task, whose check on stage covers them all.
 */
export function standing(task: Task, main: Task = task): Standing {
  const { label, tone } = STATUS[task.status]
  switch (task.status) {
    case 'proposed':
      return { turn: 'you', label, tone, hint: 'Скаут предлагает эту задачу. Возьмите её в работу или отклоните.' }
    case 'failed':
      return { turn: 'you', label, tone, hint: 'Не получилось. Можно повторить или подсказать агенту, что сделать иначе.' }
    case 'queued':
      return { turn: 'agents', label, tone, hint: 'Агент возьмёт задачу, как только освободится. Когда изменение будет на stage, вас позовут проверить.' }
    case 'in_progress':
      return { turn: 'agents', label, tone, live: true, hint: 'Агент работает над задачей — его шаги ниже.' }
    case 'ci':
      return { turn: 'agents', label, tone, hint: 'PR открыт, идут проверки. Пройдут — изменение само попадёт на stage.' }
    case 'deploying':
      return { turn: 'agents', label, tone, hint: 'Изменение в ветке stage. Ждём, когда stage его запустит.' }
    case 'on_stage': {
      if (task.verified_at) return { turn: 'done', label: 'Проверено', tone: 'ok', hint: 'Вы проверили. Уйдёт в прод с релизом проекта.' }
      // A follow-up is checked in its main task: on its own page it only says where it is.
      if (task.parent && main === task) return { turn: 'you', label, tone }
      if (main.acceptance?.state === 'checking') return { turn: 'agents', label: 'PM проверяет', tone: 'info', live: true }
      if (main.waiting_for.length > 0) {
        const open = main.waiting_for.map((w) => `#${w.ticket_number}`).join(', ')
        const hint = `Доработки ещё не на stage: ${open}. Когда выкатятся, план обновится — проверите всё одним проходом.`
        return { turn: 'agents', label: 'Ждёт доработок', tone: 'warn', hint }
      }
      const hint = 'Изменение на stage. Пройдите по плану и отметьте «Проверено» — или попросите доработать.'
      return { turn: 'you', label: 'Проверьте на stage', tone: 'act', hint }
    }
    case 'cancelled':
      // What the owner did to a scout's proposal has its own word.
      return { turn: 'done', label: task.scout?.rejected === undefined ? label : 'Отклонено', tone }
    case 'released':
      return { turn: 'done', label, tone }
  }
}
