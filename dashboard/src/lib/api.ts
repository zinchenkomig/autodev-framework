// Typed client for the AutoDev API. Same origin in production (ingress routes /api);
// set NEXT_PUBLIC_API_URL for local development.
const BASE = process.env.NEXT_PUBLIC_API_URL ?? ''

export type TaskStatus =
  | 'proposed'
  | 'queued'
  | 'in_progress'
  | 'ci'
  | 'deploying'
  | 'on_stage'
  | 'released'
  | 'failed'
  | 'cancelled'

export type Priority = 'critical' | 'high' | 'normal' | 'low'

interface TaskRef {
  id: string
  ticket_number: number
  title: string
  status: TaskStatus
}

export interface Task {
  id: string
  ticket_number: number
  title: string
  description: string | null
  project_id: string | null
  repo: string | null
  source: string
  priority: Priority
  status: TaskStatus
  assigned_to: string | null
  branch: string | null
  pr_number: number | null
  pr_url: string | null
  summary: string | null
  error: string | null
  attempts: number
  pending_fix: string | null
  pm: boolean // the PM thinks the task through before the developer starts
  model: string | null // the owner's Claude model for this task; null: the project's
  effort: string | null // the owner's Claude effort for this task; null: the project's
  brief: string | null // the PM's brief the developer followed
  complexity: 'simple' | 'normal' | 'hard' | null // the PM's rating: picks the developer's model
  acceptance: Acceptance | null // the PM's check on stage before the owner's
  principle: { text: string; state: 'proposed' | 'remembered' | 'declined' } | null // a rule the PM read in the owner's correction
  scout: ScoutFinding | null // the scout found this one
  qa: { ok: boolean; problems: string[]; skipped: string | null } | null
  // The task's code with its follow-ups as one GitHub compare; error when a follow-up doesn't replay
  full_diff: { url?: string; tasks?: number; error?: string } | null
  test_plan: string[]
  plan_checked: number[]
  plan_earlier: number[] // ticked on the previous version; to check again
  verified_at: string | null
  plan_refreshing: boolean
  waiting_for: TaskRef[]
  depends_on: string[]
  parent: TaskRef | null
  created_by: string | null
  created_at: string
  status_changed_at: string
  updated_at: string
}

export interface Acceptance {
  state: 'checking' | 'fixing' | 'accepted' | 'concerns' | 'failed'
  summary?: string
  issues?: string[]
  fixes?: number
  fix_task?: { id: string; ticket_number: number }
  at?: string
}

export interface LogEntry {
  id: string
  agent_id: string
  level: string
  message: string
  details: string | null
  created_at: string
}

interface Artifact {
  id: string
  kind: string
  name: string
  url: string
  created_at: string
}

export interface Repo {
  name: string
  version_url?: string | null
  setup?: string | null
}

type ScoutFindingKind = 'bug' | 'ux' | 'feature' | 'simplify' | 'tests' | 'debt'

interface ScoutFinding {
  kind?: ScoutFindingKind
  evidence?: string
  rejected?: string // the owner's reason
}

export type ScoutMode = 'off' | 'propose' | 'auto'

interface ScoutRun {
  state: 'requested' | 'running' | 'done' | 'failed'
  at: string
  found?: number
  summary?: string
  collecting?: boolean // gathering a batch of proposals, goes on by itself
}

/** The project's main scenarios (USE_CASES.md) as the scout last walked them on stage. */
export interface Storyboard {
  at: string
  release: string | null // the latest version in prod at the time
  scenarios: {
    name: string
    verdict: 'ok' | 'gaps'
    note: string
    steps: { caption: string; shot: string | null }[]
  }[]
}

export interface Project {
  id: string
  name: string
  repos: Repo[]
  base_branch: string
  prod_branch: string
  stage_url: string | null
  smoke_paths: string[]
  instructions: string | null
  pm: boolean // new tasks get the PM by default
  idea: string | null // what the product is and who it is for: what the scout and the PM hold it to
  principles: string | null // the owner's product principles for the PM and the developer
  scout: ScoutMode
  stage_limit: number // the scout stops at this many tasks on stage or on their way there
  scout_run: ScoutRun | null
  stage_load: number | null // what counts against stage_limit
  autopilot: number // releases autodev may still ship on its own; 0: off
  preview: { version: string; sha: string; at: string } | null // the version open side by side
  preview_url: string | null // where versions open; null: the cluster doesn't deploy this project
  storyboard: Storyboard | null
  model: string | null
  effort: string | null
  max_parallel: number
  enabled: boolean
  task_counts: Partial<Record<TaskStatus, number>>
}

export type ProjectInput = Omit<Project, 'task_counts' | 'scout_run' | 'stage_load' | 'autopilot' | 'preview' | 'preview_url' | 'storyboard'>

/** Create the repo on GitHub; a brief becomes the project's first task. */
export interface NewRepo {
  private: boolean
  brief: string
  /** A mobile game: the repo starts from the Godot template, the first task is its prototype. */
  game: boolean
}

export interface Release {
  id: string
  project_id: string | null
  version: string
  status: 'pending' | 'deployed' | 'failed'
  tasks: string[]
  release_notes: string | null
  /** Its big changes (Markdown); null while being written, "" if it couldn't be. */
  changelog: string | null
  release_prs: { repo: string; pr_number: number; pr_url: string; merged: boolean }[]
  error: string | null
  created_by: string | null // dashboard | telegram | autopilot
  tag: string | null // the git tag of a release that reached prod
  sha: string | null
  production_deployed_at: string | null
  created_at: string
}

interface SystemStatus {
  worker_online: boolean
  worker_last_seen: string | null
  developers_enabled: boolean
  paused_until: string | null
  slots: { id: string; status: string; task_id: string | null; task_ticket: number | null; task_title: string | null }[]
}

/** What a chat is about; decides the agent's context and the actions it may propose. */
export type ChatSubject = 'task' | 'project'

export interface ChatProposal {
  action: string
  label: string
  title: string
  description: string
  state: 'pending' | 'applied' | 'rejected'
  result: { task_id?: string; ticket_number?: number } | null
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant' | 'event' | 'error'
  text: string
  quote: string | null
  proposals: ChatProposal[]
  created_at: string
}

interface ChatOutcome {
  label: string
  title: string
  state: 'applied' | 'rejected'
  task_id: string | null
  ticket_number: number | null
}

export interface Chat {
  id: string
  subject: ChatSubject
  subject_id: string | null
  project_id: string | null
  title: string
  question: string | null // the owner's first message
  outcome: ChatOutcome[] // decided proposals: what the chat came to
  pending: number // proposals waiting for the owner
  state: 'idle' | 'queued' | 'answering'
  activity: string | null
  stopping: boolean
  messages: ChatMessage[]
  created_at: string
  updated_at: string
}

export type SecretEnv = 'stage' | 'prod'

// Names only: values are sealed in the repo and never come back.
export interface ProjectSecrets {
  deployed: boolean
  stage: string[]
  prod: string[]
}

/** Each agent role's Claude model and effort ('' — the CLI's default); keys as in autodev/claude_models.py. */
export type ClaudeModels = Record<string, { model: string; effort: string }>

export interface TelegramSettings {
  bot_token: string
  owner_chat_id: string
  webhook_secret: string
  webhook_url: string
}

class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
    cache: 'no-store',
  })
  if (res.status === 401 && typeof window !== 'undefined') {
    // The session is gone (signed out, or the password changed): back to the login form.
    window.location.href = `/api/auth/login?next=${encodeURIComponent(location.pathname + location.search)}`
  }
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') message = body.detail
      else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join('; ')
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })

export const api = {
  status: () => request<SystemStatus>('/api/status/'),

  projects: () => request<Project[]>('/api/projects/'),
  project: (id: string) => request<Project>(`/api/projects/${id}`),
  createProject: (p: ProjectInput, newRepo?: NewRepo) =>
    post<Project>('/api/projects/', newRepo ? { ...p, new_repo: newRepo } : p),
  updateProject: (id: string, p: Omit<ProjectInput, 'id'>) =>
    request<Project>(`/api/projects/${id}`, { method: 'PUT', body: JSON.stringify(p) }),
  /** Changes some fields: the API takes a project whole, so the rest is read right before, not taken from a screen. */
  patchProject: async (id: string, patch: Partial<ProjectInput>) => api.updateProject(id, { ...(await api.project(id)), ...patch }),
  deleteProject: (id: string) => request<void>(`/api/projects/${id}`, { method: 'DELETE' }),
  release: (id: string) => post<Release>(`/api/projects/${id}/release`),
  runScout: (id: string) => post<Project>(`/api/projects/${id}/scout`),
  /** How many releases autodev ships without the owner; 0 stops it. */
  setAutopilot: (id: string, releases: number) =>
    request<Project>(`/api/projects/${id}/autopilot`, { method: 'PUT', body: JSON.stringify({ releases }) }),
  /** Open a version side by side: the preview stage switches to it. */
  openVersion: (id: string, releaseId: string) => post<Project>(`/api/projects/${id}/preview`, { release_id: releaseId }),
  secrets: (id: string) => request<ProjectSecrets>(`/api/projects/${id}/secrets`),
  setSecret: (id: string, env: SecretEnv, name: string, value: string) =>
    request<ProjectSecrets>(`/api/projects/${id}/secrets/${env}/${encodeURIComponent(name)}`, {
      method: 'PUT',
      body: JSON.stringify({ value }),
    }),
  deleteSecret: (id: string, env: SecretEnv, name: string) =>
    request<ProjectSecrets>(`/api/projects/${id}/secrets/${env}/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  releases: (projectId?: string) =>
    request<Release[]>(`/api/releases/${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''}`),

  tasks: (projectId?: string) =>
    request<Task[]>(`/api/tasks/?limit=500${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ''}`),
  tasksIn: (statuses: TaskStatus[], projectId?: string, limit = 500) =>
    request<Task[]>(
      `/api/tasks/?limit=${limit}${statuses.map((s) => `&status=${s}`).join('')}${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ''}`,
    ),
  task: (id: string) => request<Task>(`/api/tasks/${id}`),
  children: (id: string) => request<Task[]>(`/api/tasks/?parent_id=${encodeURIComponent(id)}`),
  createTask: (t: { title: string; description: string; project_id: string; priority: Priority; pm?: boolean; model?: string | null; effort?: string | null }) =>
    post<Task>('/api/tasks/', t),
  updateTask: (id: string, t: Partial<Pick<Task, 'title' | 'description' | 'priority' | 'pm'>> & { model?: string; effort?: string }) =>
    request<Task>(`/api/tasks/${id}`, { method: 'PATCH', body: JSON.stringify(t) }),
  deleteTask: (id: string) => request<void>(`/api/tasks/${id}`, { method: 'DELETE' }),
  cancelTask: (id: string) => post<Task>(`/api/tasks/${id}/cancel`),
  retryTask: (id: string) => post<Task>(`/api/tasks/${id}/retry`),
  approveTask: (id: string) => post<Task>(`/api/tasks/${id}/approve`),
  rejectTask: (id: string, reason: string) => post<Task>(`/api/tasks/${id}/reject`, { reason }),
  decidePrinciple: (id: string, remember: boolean) => post<Task>(`/api/tasks/${id}/principle`, { remember }),
  feedback: (id: string, text: string) => post<Task>(`/api/tasks/${id}/feedback`, { text }),
  checkStep: (id: string, step: number, done: boolean) => post<Task>(`/api/tasks/${id}/plan/${step}`, { done }),
  refreshPlan: (id: string) => post<Task>(`/api/tasks/${id}/plan/refresh`),
  verifyTask: (id: string, verified: boolean) => post<Task>(`/api/tasks/${id}/verify`, { verified }),
  logs: (id: string, after?: string) =>
    request<LogEntry[]>(`/api/tasks/${id}/logs${after ? `?after=${encodeURIComponent(after)}` : ''}`),
  artifacts: (id: string) => request<Artifact[]>(`/api/tasks/${id}/artifacts`),
  artifactUrl: (path: string) => `${BASE}${path}`,
  shotUrl: (projectId: string, shot: string) => `${BASE}/api/projects/${projectId}/shots/${shot}`,

  chats: (subject: ChatSubject, subjectId: string) =>
    request<Chat[]>(`/api/chats/?subject=${subject}&subject_id=${encodeURIComponent(subjectId)}`),
  /** A new chat with its first question. */
  allChats: (projectId?: string) =>
    request<Chat[]>(`/api/chats/?limit=100${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ''}`),
  createChat: (subject: ChatSubject, subjectId: string, text: string, quote?: string | null) =>
    post<Chat>('/api/chats/', { subject, subject_id: subjectId, text, quote: quote ?? null }),
  /** Chats where the agent proposed something and the owner hasn't answered. */
  pendingChats: async (projectId?: string) =>
    // The filter is the API's; an API from before it returns every chat, hence the second look.
    (await request<Chat[]>(`/api/chats/?pending=true${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ''}`)).filter(
      (c) => c.pending > 0,
    ),
  chat: (id: string) => request<Chat>(`/api/chats/${id}`),
  deleteChat: (id: string) => request<void>(`/api/chats/${id}`, { method: 'DELETE' }),
  sendChat: (id: string, text: string, quote?: string | null) =>
    post<Chat>(`/api/chats/${id}/messages`, { text, quote: quote ?? null }),
  stopChat: (id: string) => post<Chat>(`/api/chats/${id}/stop`),
  decideProposal: (id: string, messageId: string, index: number, approve: boolean) =>
    post<Chat>(`/api/chats/${id}/messages/${messageId}/proposals/${index}`, { approve }),

  toggleDevelopers: () => post<{ enabled: boolean }>('/api/agents/developer/toggle'),

  claudeModels: () => request<ClaudeModels>('/api/settings/claude-models'),
  saveClaudeModels: (picks: ClaudeModels) =>
    request<ClaudeModels>('/api/settings/claude-models', { method: 'PUT', body: JSON.stringify(picks) }),
  telegram: () => request<TelegramSettings>('/api/settings/telegram'),
  saveTelegram: (s: TelegramSettings) =>
    request<{ status: string }>('/api/settings/telegram', { method: 'PUT', body: JSON.stringify(s) }),
  testTelegram: (s: { bot_token?: string; owner_chat_id?: string }) =>
    post<{ success: boolean; message: string; bot_username: string | null }>('/api/settings/telegram/test', s),
  detectChat: (bot_token?: string) =>
    post<{ chat_id: string; name: string }>('/api/settings/telegram/detect-chat', { bot_token }),
  setWebhook: () => post<{ status: string; webhook_url: string }>('/api/settings/telegram/webhook'),
}
