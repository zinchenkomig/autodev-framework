'use client'

import { Lightbulb } from 'lucide-react'
import type { Task } from '@/lib/api'
import { Button, Card } from '../ui'

/** A rule of the owner's taste the PM read in their correction: remembered with one tap, for every next task. */
export function PrincipleCard({ task, busy, onDecide }: { task: Task; busy: boolean; onDecide: (remember: boolean) => void }) {
  if (task.principle?.state !== 'proposed') return null
  return (
    <Card className="space-y-3 p-4">
      <div className="flex items-center gap-2 text-sm font-semibold text-muted">
        <Lightbulb size={16} className="text-accent" />
        PM предлагает запомнить принцип
      </div>
      <p className="text-[15px]">{task.principle.text}</p>
      <p className="text-xs text-muted">
        Из вашей правки к #{task.ticket_number}. Запомненный принцип учитывают все агенты в следующих задачах — правка не понадобится снова.
      </p>
      <div className="flex gap-2">
        <Button variant="primary" disabled={busy} onClick={() => onDecide(true)}>
          Запомнить
        </Button>
        <Button disabled={busy} onClick={() => onDecide(false)}>
          Не надо
        </Button>
      </div>
    </Card>
  )
}
