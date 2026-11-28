import { api, type Chat, type Project, type Release, type Task, type TaskStatus } from './api'
import { PRIORITIES } from './format'
import { stack, type Stack } from './stack'
import { standing } from './standing'

/** A project's changes on stage: sending them to prod is the owner's last step. */
export interface Shipment {
  project: Project
  onStage: number
  verified: number
  /** ready: every change is checked; unchecked: some aren't; releasing: a release is on its way. */
  state: 'ready' | 'unchecked' | 'releasing'
}

/** The home screen: every task under whose move it is, and what else waits for the owner. */
export interface Feed {
  you: Stack[]
  agents: Stack[]
  /** Checked on stage or in prod. */
  done: Stack[]
  /** Cancelled, and proposals the owner rejected: out of the way, still there to bring back. */
  dropped: Stack[]
  shipments: Shipment[]
  /** Chats where the agent proposed something and waits for a yes or a no. */
  chats: Chat[]
  /** How many things won't move until the owner acts: the number on the nav. */
  waiting: number
}

// Within a list: what is closest to the owner goes first, the queue and the scout's ideas last.
/** Tasks that are still going somewhere: all of them fit in one request, whatever the history holds. */
export const OPEN: TaskStatus[] = ['proposed', 'queued', 'in_progress', 'ci', 'deploying', 'on_stage', 'failed']
/** Tasks that came to an end; the lists show the latest of them. */
export const CLOSED: TaskStatus[] = ['released', 'cancelled']

const ORDER: TaskStatus[] = ['failed', 'on_stage', 'deploying', 'ci', 'in_progress', 'queued', 'proposed', 'released', 'cancelled']

function inOrder(a: Stack, b: Stack): number {
  const [x, y] = [a.active ?? a.task, b.active ?? b.task]
  if (x.status !== y.status) return ORDER.indexOf(x.status) - ORDER.indexOf(y.status)
  // The queue reads the way the agents take it: by priority, then the oldest.
  if (x.status === 'queued') {
    return PRIORITIES.indexOf(x.priority) - PRIORITIES.indexOf(y.priority) || x.ticket_number - y.ticket_number
  }
  // Otherwise the latest change first; the number settles ties, so cards don't swap between polls.
  return y.status_changed_at.localeCompare(x.status_changed_at) || y.ticket_number - x.ticket_number
}

/**
 * What a release would take to prod: follow-ups go out with their main task and are checked in it.
 * A follow-up that landed after its main task was released counts on its own, under the main task's mark.
 */
export function onStage(tasks: Task[]): Stack[] {
  return stack(tasks.filter((t) => t.status === 'on_stage'))
}

export function buildFeed(tasks: Task[], projects: Project[], releases: Release[], chats: Chat[] = []): Feed {
  const feed: Feed = { you: [], agents: [], done: [], dropped: [], shipments: [], chats, waiting: 0 }
  // Follow-ups stack into their main task's card, which stands where the work on it is.
  for (const s of stack(tasks)) {
    const decides = s.active ?? s.task
    feed[decides.status === 'cancelled' ? 'dropped' : standing(decides, s.task).turn].push(s)
  }
  for (const list of [feed.you, feed.agents, feed.done, feed.dropped]) list.sort(inOrder)

  const releasing = new Set(releases.filter((r) => r.status === 'pending').map((r) => r.project_id))
  for (const project of projects) {
    const mine = onStage(tasks.filter((t) => t.project_id === project.id))
    const verified = mine.filter((s) => s.task.verified_at).length
    if (releasing.has(project.id)) feed.shipments.push({ project, onStage: mine.length, verified, state: 'releasing' })
    else if (mine.length > 0)
      feed.shipments.push({ project, onStage: mine.length, verified, state: verified === mine.length ? 'ready' : 'unchecked' })
  }
  feed.waiting = feed.you.length + chats.length + feed.shipments.filter((s) => s.state === 'ready').length
  return feed
}

/** What the shell shows on every screen: the projects, and how much waits for the owner (from the only statuses that can). */
export async function fetchOverview(): Promise<{ projects: Project[]; waiting: number }> {
  const [tasks, projects, releases, chats] = await Promise.all([
    api.tasksIn(['on_stage', 'failed', 'proposed']),
    api.projects(),
    api.releases(),
    api.pendingChats(),
  ])
  return { projects, waiting: buildFeed(tasks, projects, releases, chats).waiting }
}
