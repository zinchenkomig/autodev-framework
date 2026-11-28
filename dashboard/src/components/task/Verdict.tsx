import { CheckCircle2, MessageSquarePlus } from 'lucide-react'
import Link from 'next/link'
import { Button } from '@/components/ui'
import type { Task } from '@/lib/api'

/**
 * The owner's answer to a change on stage, at the bottom of the screen all the way down the page:
 * «Проверено» or «Доработать» until they give it; after «Проверено», taking it back and the way
 * to the release — in the same place.
 */
export function Verdict({
  task,
  busy,
  onVerify,
  onRework,
}: {
  task: Task
  busy: boolean
  onVerify: (verified: boolean) => void
  onRework: () => void
}) {
  return (
    <div className="sticky bottom-[calc(3.6rem+env(safe-area-inset-bottom))] z-20 -mx-4 flex gap-2 border-t border-line bg-bg/95 px-4 py-2 backdrop-blur sm:bottom-4 sm:mx-0 sm:rounded-2xl sm:border sm:bg-surface/95 sm:p-2 sm:shadow-lg">
      {task.verified_at ? (
        <>
          <Button className="flex-1" disabled={busy} onClick={() => onVerify(false)}>
            Снять отметку
          </Button>
          <Link href={`/projects/${task.project_id}`} className="flex-1">
            <Button className="w-full">К релизу →</Button>
          </Link>
        </>
      ) : (
        <>
          <Button className="flex-1" onClick={onRework}>
            <MessageSquarePlus size={16} /> Доработать
          </Button>
          {/* Open follow-ups will change what there is to check. */}
          <Button className="flex-1" variant="primary" disabled={busy || task.waiting_for.length > 0} onClick={() => onVerify(true)}>
            <CheckCircle2 size={16} /> Проверено
          </Button>
        </>
      )}
    </div>
  )
}
