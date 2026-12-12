export type Criterion = {
  id: string
  description: string
  rule: { left: string; operator: 'eq' | 'le' | 'ge'; right: string } | null
}
export type Milestone = {
  id: string
  title: string
  deliverable: string
  objective_ids: string[]
  depends_on: string[]
}
export type TaskSpec = {
  title: string
  problem: string
  deliverable: string
  constraints: string[]
  time_budget: string
  criteria: Criterion[]
  milestones: Milestone[]
}
export type Artifact = {
  version: number
  milestone_id: string
  parent: number
  content: string
  values: Record<string, string>
  source_ids: string[]
  contribution: string
  note: string
  digest: string
  contract_version: number
  at: number
  session_id: string
  turn_id: string
}
export type Review = {
  id: string
  artifact_version: number
  contract_version: number
  at: number
  stale: boolean
  status: string
  model: string
  limitations: string[]
  results: {
    criterion_id: string
    description: string
    method: string
    status: string
    note: string
    quote: string
  }[]
}
export type Inquiry = {
  id: string
  version: number
  state: string
  proposal: TaskSpec | null
  proposal_authority: string
  proposal_source: { session_id: string; turn_id: string }
  contract: { version: number; spec: TaskSpec; at: number } | null
  context_changed: boolean
  current_milestone: string
  milestone_states: Record<string, string>
  artifact: Artifact | null
  artifact_history: Omit<Artifact, 'content' | 'values'>[]
  reviews: Review[]
  abilities: {
    id: string
    name: string
    status: string
    achieved?: string[]
    missing?: string[]
    model_feedback_used?: boolean
    next_check?: string
    due_at?: number | null
  }[]
  decisions: {
    reason: string
    milestone_id: string
    authority: string
    at: number
    contract_version?: number
  }[]
  activities: {
    id: string
    kind: string
    state: string
    reference_id: string
    objective_id: string
    artifact_version: number
    at: number
  }[]
  contract_history: { version: number; spec: TaskSpec; at: number }[]
}
export type InquiryData = {
  project_id: string
  project_name: string
  source_revision: number
  active_task_id: string
  objectives: { id: string; name: string; module_id: string }[]
  sources?: { id: string; label: string }[]
  tasks: { id: string; title: string; state: string; updated_at: number }[]
  task: Inquiry | null
  diff?: string
}
export type InquiryJob = {
  id: string
  status: string
  kind: string
  task_id: string
  artifact_version: number
  error?: string
  result_task_id?: string
}
export type Translate = (zh: string, en: string) => string
export const inquiryButton =
  'rounded-xl border border-border px-3 py-2 text-sm transition hover:border-primary/50 disabled:opacity-40'
export const inquiryInput =
  'mt-2 block w-full rounded-xl border border-border bg-background p-3 text-sm'
export function newInquiryId(prefix = 'request') {
  return (
    prefix +
    '-' +
    (globalThis.crypto?.randomUUID?.() || Date.now() + '-' + Math.random().toString(36).slice(2))
  )
}
