'use client'

import { AlertTriangle, CheckCircle2, Route } from 'lucide-react'
import { useState } from 'react'
import { api, type Project } from '@/lib/api'
import { ago } from '@/lib/format'
import { Card, Lightbox } from './ui'

/** The project's main scenarios as the scout last walked them on stage: a verdict and a screenshot per step. */
export function ScenariosCard({ project }: { project: Project }) {
  const [open, setOpen] = useState<{ scenario: number; step: number } | null>(null)
  const board = project.storyboard
  if (!board) return null
  return (
    <Card className="space-y-4 p-4">
      <div>
        <div className="flex items-center gap-2">
          <Route size={18} className="text-accent" />
          <span className="font-semibold">Главные сценарии</span>
        </div>
        <p className="mt-1 text-xs text-muted">
          Как скаут прошёл их на stage {ago(board.at)}
          {board.release ? `, после ${board.release}` : ''}
        </p>
      </div>
      {board.scenarios.map((scenario, i) => {
        const shots = scenario.steps.filter((step) => step.shot)
        return (
          <div key={i} className="space-y-2">
            <div className="flex items-start gap-2">
              {scenario.verdict === 'ok' ? (
                <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-ok" />
              ) : (
                <AlertTriangle size={16} className="mt-0.5 shrink-0 text-warn" />
              )}
              <div className="min-w-0">
                <div className="text-[15px] font-medium">{scenario.name}</div>
                {scenario.verdict !== 'ok' && scenario.note && <p className="text-sm text-muted">{scenario.note}</p>}
              </div>
            </div>
            {shots.length > 0 && (
              <div className="no-scrollbar -mx-1 flex snap-x items-start gap-2 overflow-x-auto px-1">
                {shots.map((step, j) => (
                  <button
                    key={step.shot}
                    onClick={() => setOpen({ scenario: i, step: j })}
                    className="w-24 shrink-0 snap-start text-left"
                    aria-label={`Шаг ${j + 1}: ${step.caption}`}
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={api.shotUrl(project.id, step.shot!)}
                      alt=""
                      loading="lazy"
                      className="aspect-[390/844] w-full rounded-lg border border-line object-cover object-top"
                    />
                    <span className="mt-1 line-clamp-3 block text-xs text-muted">
                      {j + 1}. {step.caption}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )
      })}
      <Lightbox
        images={(open ? board.scenarios[open.scenario].steps.filter((s) => s.shot) : []).map((step, j) => ({
          src: api.shotUrl(project.id, step.shot!),
          caption: `${j + 1}. ${step.caption}`,
        }))}
        index={open?.step ?? null}
        onIndex={(step) => setOpen((o) => (o ? { ...o, step } : null))}
        onClose={() => setOpen(null)}
      />
    </Card>
  )
}
