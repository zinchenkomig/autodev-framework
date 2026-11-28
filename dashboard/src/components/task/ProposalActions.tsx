import { Check, X } from 'lucide-react'
import { Button } from '@/components/ui'
import { api, type Task } from '@/lib/api'

/** The owner's answer to a scout's proposal: take it into work, or reject it with a reason. */
export function ProposalActions({ task, busy, act }: { task: Task; busy: boolean; act: (request: () => Promise<Task>) => void }) {
  function reject() {
    const reason = prompt('Почему не нужно? Скаут и PM это учтут. Можно оставить пустым.')
    if (reason !== null) act(() => api.rejectTask(task.id, reason))
  }
  return (
    <>
      <Button size="sm" variant="primary" disabled={busy} onClick={() => act(() => api.approveTask(task.id))}>
        <Check size={15} /> В работу
      </Button>
      <Button size="sm" disabled={busy} onClick={reject}>
        <X size={15} /> Отклонить
      </Button>
    </>
  )
}
