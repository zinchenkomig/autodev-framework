'use client'

import { useCallback, useEffect, useRef, useState } from 'react'

/** The last answer under each `keep` key, for the life of the tab. */
const kept = new Map<string, unknown>()

/**
 * Fetch on mount and every `intervalMs` while the tab is visible. A response
 * that arrives after `deps` changed is dropped, so a slow request made with old
 * parameters (e.g. before the stored project filter was read) can't overwrite
 * fresh data.
 *
 * With `keep`, a screen the owner comes back to starts from what it showed last
 * time instead of from nothing: a long list is there at once, at the same height,
 * so going back lands where they left it.
 */
export function usePoll<T>(fetcher: () => Promise<T>, intervalMs: number, deps: unknown[] = [], keep?: string) {
  const [data, setData] = useState<T | null>(() => (keep ? ((kept.get(keep) as T | undefined) ?? null) : null))
  const [error, setError] = useState<Error | null>(null)
  const fetcherRef = useRef(fetcher)
  fetcherRef.current = fetcher
  const generation = useRef(0)

  const refresh = useCallback(async () => {
    const gen = generation.current
    try {
      const next = await fetcherRef.current()
      if (gen !== generation.current) return
      if (keep) kept.set(keep, next)
      setData(next)
      setError(null)
    } catch (e) {
      if (gen === generation.current) setError(e as Error)
    }
  }, [keep])

  useEffect(() => {
    generation.current += 1
    let timer: ReturnType<typeof setInterval> | undefined
    const stop = () => {
      clearInterval(timer)
      timer = undefined
    }
    const start = () => {
      stop()
      refresh()
      timer = setInterval(refresh, intervalMs)
    }
    const onVisibility = () => (document.hidden ? stop() : start())
    start()
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      stop()
      document.removeEventListener('visibilitychange', onVisibility)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refresh, intervalMs, ...deps])

  return { data, error, refresh, setData }
}

/** localStorage-backed state; falls back to memory when storage is unavailable. */
export function useStoredState<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(initial)
  useEffect(() => {
    try {
      const raw = localStorage.getItem(key)
      // Read after mount so the static prerender and the first client render match.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      if (raw !== null) setValue(JSON.parse(raw) as T)
    } catch {
      /* ignore */
    }
  }, [key])
  const update = useCallback(
    (next: T) => {
      setValue(next)
      try {
        localStorage.setItem(key, JSON.stringify(next))
      } catch {
        /* ignore */
      }
    },
    [key],
  )
  return [value, update] as const
}

export const ALL_PROJECTS = '*'

/**
 * The project filter of a page, remembered under `key`. `projects` are the ones that can be
 * picked (null while loading): a stored project that is no longer among them — deleted, say —
 * reads as "all", so the page never gets stuck on a filter that has no chip to switch off.
 */
export function useProjectFilter(key: string, projects: { id: string }[] | null) {
  const [stored, setFilter] = useStoredState<string>(key, ALL_PROJECTS)
  const filter = !projects || projects.some((p) => p.id === stored) ? stored : ALL_PROJECTS
  return [filter, setFilter] as const
}
