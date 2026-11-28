'use client'

import { ArrowLeft, Loader2 } from 'lucide-react'
import Link from 'next/link'
import { useParams, useRouter } from 'next/navigation'
import { useState } from 'react'
import { ProjectForm } from '@/components/ProjectForm'
import { SecretsCard } from '@/components/SecretsCard'
import { Button, Card, ErrorNote } from '@/components/ui'
import { api } from '@/lib/api'
import { usePoll } from '@/lib/hooks'
import { useShell } from '@/components/Shell'

/** What a project is set up with: the product, its agents, its repo, its secrets. */
export default function ProjectSettingsPage() {
  const { id } = useParams<{ id: string }>()
  const router = useRouter()
  const { refresh: refreshShell } = useShell()
  const project = usePoll(() => api.project(id), 60000, [id])
  const [error, setError] = useState<string | null>(null)

  const p = project.data
  if (project.error && !p) return <ErrorNote error={project.error} />
  if (!p) return <Loader2 className="mx-auto mt-16 animate-spin text-muted" />

  async function remove() {
    if (!confirm('Удалить проект? Возможно только если в нём нет задач.')) return
    try {
      await api.deleteProject(id)
      await refreshShell()
      router.push('/projects')
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <Link href={`/projects/${id}`} className="inline-flex items-center gap-1 text-sm text-muted hover:text-fg">
        <ArrowLeft size={16} /> {p.name}
      </Link>
      <h1 className="text-xl font-semibold">Настройки проекта</h1>
      <Card className="p-4">
        <ProjectForm
          initial={p}
          isNew={false}
          onSubmit={async (next) => {
            // The pause and the scout's mode are switched on the project page, not here: keep what they are now.
            const { id: _id, enabled: _enabled, scout: _scout, ...shown } = next
            void [_id, _enabled, _scout]
            await api.patchProject(id, shown)
            await refreshShell()
            router.push(`/projects/${id}`)
          }}
        />
      </Card>
      <SecretsCard projectId={id} />
      <div className="space-y-2">
        <Button variant="danger" size="sm" onClick={remove}>
          Удалить проект
        </Button>
        <ErrorNote error={error} />
      </div>
    </div>
  )
}
