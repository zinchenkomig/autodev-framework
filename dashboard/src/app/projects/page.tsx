'use client'

import { Plus } from 'lucide-react'
import Link from 'next/link'
import { useShell } from '@/components/Shell'
import { Badge, Button, Card, Empty, ErrorNote } from '@/components/ui'
import { api } from '@/lib/api'
import { OPEN, buildFeed } from '@/lib/feed'
import { usePoll } from '@/lib/hooks'

/** Everything that isn't finished: enough to count what waits and what is in the works. */
const fetchOpen = () => Promise.all([api.tasksIn(OPEN), api.releases(), api.pendingChats()])

export default function ProjectsPage() {
  const { projects } = useShell()
  const open = usePoll(fetchOpen, 15000)
  const [tasks, releases, chats] = open.data ?? [[], [], []]
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Проекты</h1>
        <Link href="/projects/new">
          <Button size="sm">
            <Plus size={15} /> Проект
          </Button>
        </Link>
      </div>
      <ErrorNote error={open.error} />
      {projects?.length === 0 && <Empty>Проектов пока нет</Empty>}
      <div className="space-y-3">
        {projects?.map((p) => {
          // The same lists as on the home screen narrowed to this project.
          const mine = <T extends { project_id: string | null }>(items: T[]) => items.filter((x) => x.project_id === p.id)
          const feed = buildFeed(mine(tasks), [p], releases, mine(chats))
          return (
            <Link key={p.id} href={`/projects/${p.id}`} className="block">
              <Card className="p-4 transition hover:border-accent/50">
                <div className="flex flex-wrap items-center gap-2 font-semibold">
                  {p.name}
                  {!p.enabled && <Badge tone="warn">на паузе</Badge>}
                </div>
                <div className="truncate text-sm text-muted">{p.repos.map((r) => r.name).join(', ')}</div>
                <div className="mt-3 flex gap-6 text-sm">
                  <Stat label="ждут вас" value={feed.waiting} tone="text-accent" />
                  <Stat label="в работе" value={feed.agents.length} />
                  <Stat label="на stage" value={feed.shipments[0]?.onStage ?? 0} tone="text-ok" />
                </div>
              </Card>
            </Link>
          )
        })}
      </div>
    </div>
  )
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <div>
      <div className={`text-lg font-semibold ${value ? (tone ?? '') : 'text-muted'}`}>{value}</div>
      <div className="text-xs text-muted">{label}</div>
    </div>
  )
}
