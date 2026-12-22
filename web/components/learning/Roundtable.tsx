'use client'

import Link from 'next/link'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useParams, useRouter, useSearchParams } from 'next/navigation'
import { LearningShell } from './LearningShell'
import Tooltip from '@/shared/ui/Tooltip'
import MarkdownRenderer from '@/components/common/MarkdownRenderer'
import { apiUrl } from '@/shared/api/client'
import {
  learningProjectRoute,
  projectEndpoint,
  projectRequest,
  type LearningProject,
} from '@/lib/learning-project-api'
import { MASTERY_OPENING_SCOPE, masterySessionRoute } from '@/lib/mastery-mode'
import { masterySessionRoute as existingSessionRoute } from '@/lib/learning-routes'
import { setPendingPrompt } from '@/lib/pending-prompt'
import { startVisibleEventStream } from '@/lib/visible-event-stream'
import { scopedUrl } from '@/lib/workspace-scope'

type SeatId = 'example' | 'skeptic' | 'boundary' | 'transfer'

type SeatInfo = {
  id: string
  name: string
  stance: string
  description: string
}

type SourceItem = {
  id: string
  title: string
  start?: number
  end?: number
  excerpt?: string
}

type RoundCorrection = {
  target_message_id: string
  issue: string
  clarification: string
}

type RoundtableMessage = {
  id: string
  role: 'moderator' | 'seat' | 'human' | 'review'
  seat?: string
  seat_name?: string
  stance?: string
  stance_point?: string
  moderator_focus?: string
  moderator_reason?: string
  controversy_axis?: string
  diagnostic_anchor?: string
  target_seat?: string | null
  round?: number
  text: string
  source_ids?: string[]
  responds_to?: string[]
  next_question?: string
  student_invitation?: string
  yield_reason?: string
  focal_disagreements?: string[]
  corrections?: RoundCorrection[]
  at: number
}

type SeatStance = {
  seat: SeatId
  position: 'agree' | 'reserve' | 'disagree'
  reason: string
}

type ConclusionPoint = {
  point: string
  seat_stances: SeatStance[]
  human_turn_ids: string[]
  source_ids: string[]
}

type CognitiveConflict = {
  claim_a: string
  claim_b: string
  learner_position?: string
  why_it_matters: string
}

type VerificationHypothesis = {
  hypothesis: string
  verification_focus: string
  suggested_evidence_kind: 'explanation' | 'application' | 'transfer'
  source_ids: string[]
}

type ConclusionCard = {
  version?: number
  summary: string
  consensus: ConclusionPoint[]
  dissent: ConclusionPoint[]
  cognitive_conflicts?: CognitiveConflict[]
  hypotheses_to_verify?: VerificationHypothesis[]
  open_questions: string[]
  human_turn_ids: string[]
  source_ids: string[]
  disclaimer?: string
  models?: string[]
  created_at?: number
}

type RoundtableRecommendation = {
  objective_id: string
  objective_name: string
  objective_type: string
  recommended_seats: SeatId[]
  reason: string
  diagnostic_summary: {
    missing_abilities: string[]
    attempts: number
    independent_successes: number
    assisted_successes: number
    recent_mistakes_count: number
    goal_achieved: boolean
  }
}

type RoundtableSession = {
  id: string
  project: string
  objective_id: string
  objective_name: string
  topic_question: string
  enabled_seats: SeatId[]
  moderator: SeatInfo
  seats: SeatInfo[]
  state: 'running' | 'awaiting_student' | 'paused' | 'auditing' | 'concluded' | 'failed' | 'stale'
  round: number
  completed_round_count?: number
  can_finish?: boolean
  epoch?: number
  active_step?: { kind: string; seat?: string; round?: number } | null
  pending_steps_count?: number
  ai_turn_count: number
  human_turn_count: number
  messages: RoundtableMessage[]
  round_reviews?: Array<{
    id: string
    round: number
    corrections: RoundCorrection[]
    focal_disagreements: string[]
    moderator_summary: string
    next_question: string
    source_ids: string[]
  }>
  conclusion: ConclusionCard | null
  sources: SourceItem[]
  topic_only?: boolean
  stale?: boolean
  error?: string
  disclaimer: string
  inquiry_context?: {
    task_id: string
    title: string
    milestone_id: string
    artifact_version: number
  } | null
  created_at: number
  updated_at: number
}

type RoundtableSummary = {
  id: string
  objective_id: string
  objective_name: string
  topic_question: string
  enabled_seats: SeatId[]
  state: RoundtableSession['state']
  stale?: boolean
  round: number
  completed_round_count?: number
  ai_turn_count: number
  human_turn_count: number
  has_conclusion: boolean
  created_at: number
  updated_at: number
}

type InquiryArtifactOption = {
  key: string
  taskId: string
  version: number
  objectiveIds: string[]
  label: string
}

type InquiryCatalogResponse = {
  tasks?: Array<{
    id: string
    title: string
    state: string
    confirmed?: boolean
    objective_ids?: string[]
    latest_version?: number
    artifact_count?: number
    artifacts?: Array<{
      version: number
      milestone_id: string
      milestone_title?: string
      objective_ids?: string[]
      contribution?: string
      linkable?: boolean
    }>
  }>
}

const SEALED_SEATS: Array<{ id: SeatId; name: string; stance: string; description: string }> = [
  {
    id: 'example',
    name: '举例应用派',
    stance: '举例应用',
    description: '用具体例子、数值或实际情境检验观点是否站得住脚。',
  },
  {
    id: 'skeptic',
    name: '质疑反例派',
    stance: '质疑反例',
    description: '追问隐含前提、寻找反例与论证漏洞，不轻易认同结论。',
  },
  {
    id: 'boundary',
    name: '方法边界派',
    stance: '方法边界',
    description: '比较不同思路的适用条件、前置知识与边界限制。',
  },
  {
    id: 'transfer',
    name: '迁移变式派',
    stance: '迁移变式',
    description: '将核心思路放到陌生情境、变式条件或跨知识点问题中检验能否真正迁移。',
  },
]

const SEAT_ACCENTS: Record<string, string> = {
  example: 'border-l-4 border-l-sky-500',
  skeptic: 'border-l-4 border-l-amber-500',
  boundary: 'border-l-4 border-l-violet-500',
  transfer: 'border-l-4 border-l-teal-500',
  jinjin: 'border-l-4 border-l-emerald-500',
}

const EVIDENCE_KIND_LABELS: Record<'explanation' | 'application' | 'transfer', string> = {
  explanation: '解释验证',
  application: '应用验证',
  transfer: '迁移验证',
}

const POSITION_LABELS: Record<SeatStance['position'], string> = {
  agree: '同意',
  reserve: '保留',
  disagree: '反对',
}

const STATE_LABELS: Record<RoundtableSession['state'], string> = {
  running: 'AI 互辩中',
  awaiting_student: '等待你的插话',
  paused: '已暂停',
  auditing: '独立结题审校中',
  concluded: '已生成结论卡',
  failed: '步骤待重试',
  stale: '历史只读（资料已更新）',
}

const btn =
  'rounded-xl border border-border px-3 py-2 text-sm transition-colors disabled:opacity-40 hover:bg-muted'

function makeRequestId(prefix: string): string {
  const raw =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  return `${prefix}-${raw}`.slice(0, 110)
}

function seatLabel(seatId?: string | null): string {
  if (!seatId) return ''
  const found = SEALED_SEATS.find(s => s.id === seatId)
  return found ? found.name : seatId
}

export default function Roundtable() {
  const { pathId } = useParams<{ pathId: string }>()
  const router = useRouter()
  const search = useSearchParams()
  const selected = search.get('roundtable') || search.get('session') || ''
  const initialInquiryId = search.get('inquiry_id') || ''
  const initialArtifactVersion = Number(search.get('artifact_version') || 0)

  const [project, setProject] = useState<LearningProject | null>(null)
  const [history, setHistory] = useState<RoundtableSummary[]>([])
  const [session, setSession] = useState<RoundtableSession | null>(null)
  const [inquiryOptions, setInquiryOptions] = useState<InquiryArtifactOption[]>([])

  const [objective, setObjective] = useState(search.get('objective') || '')
  const [selectedSeats, setSelectedSeats] = useState<SeatId[]>(['example', 'skeptic', 'boundary'])
  const [seatsTouched, setSeatsTouched] = useState(false)
  const [recommendation, setRecommendation] = useState<RoundtableRecommendation | null>(null)
  const [prompt, setPrompt] = useState('')
  const [inquiryChoice, setInquiryChoice] = useState(
    initialInquiryId && initialArtifactVersion > 0
      ? `${initialInquiryId}:${initialArtifactVersion}`
      : ''
  )

  const [interjectText, setInterjectText] = useState('')
  const [targetSeat, setTargetSeat] = useState<SeatId | ''>('')
  const [seatHint, setSeatHint] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const alive = useRef(true)
  const requestSeq = useRef(0)
  const bottomRef = useRef<HTMLDivElement>(null)

  const base = projectEndpoint(pathId) + '/roundtables'
  const sessionRoute = useCallback(
    (rid?: string) =>
      scopedUrl(
        '/learning/projects/' +
          encodeURIComponent(pathId) +
          '/roundtable' +
          (rid ? '?roundtable=' + encodeURIComponent(rid) : '')
      ),
    [pathId]
  )

  const loadAll = useCallback(async () => {
    const seq = ++requestSeq.current
    try {
      const [p, list, current, catalog] = await Promise.all([
        projectRequest<LearningProject>(projectEndpoint(pathId) + '/project'),
        projectRequest<RoundtableSummary[]>(base),
        selected
          ? projectRequest<RoundtableSession>(base + '/' + encodeURIComponent(selected))
          : Promise.resolve(null),
        projectRequest<InquiryCatalogResponse>(projectEndpoint(pathId) + '/inquiry/catalog').catch(
          () => null
        ),
      ])
      if (!alive.current || seq !== requestSeq.current) return
      setProject(p)
      setHistory(list)
      setSession(current)
      setObjective(old => old || p.topic.map.modules[0]?.knowledge_points[0]?.id || '')
      if (catalog?.tasks?.length) {
        const opts: InquiryArtifactOption[] = []
        for (const task of catalog.tasks) {
          if (task.artifacts?.length) {
            for (const art of task.artifacts) {
              if (art.linkable === false) continue
              const msLabel = art.milestone_title ? ` · ${art.milestone_title}` : ''
              opts.push({
                key: `${task.id}:${art.version}`,
                taskId: task.id,
                version: art.version,
                objectiveIds: art.objective_ids || task.objective_ids || [],
                label: `${task.title}${msLabel} · 第 ${art.version} 版作品`,
              })
            }
          } else if (task.confirmed !== false) {
            const latest = Number(task.latest_version || task.artifact_count || 0)
            if (latest > 0) {
              opts.push({
                key: `${task.id}:${latest}`,
                taskId: task.id,
                version: latest,
                objectiveIds: task.objective_ids || [],
                label: `${task.title} · 第 ${latest} 版作品`,
              })
            }
          }
        }
        setInquiryOptions(opts)
      } else {
        setInquiryOptions([])
      }
      setError('')
    } catch (e) {
      if (alive.current && seq === requestSeq.current) {
        setError(e instanceof Error ? e.message : '读取圆桌研讨失败，请重试')
      }
    }
  }, [pathId, base, selected])

  const refreshSession = useCallback(async () => {
    if (!selected) return
    try {
      const latest = await projectRequest<RoundtableSession>(
        base + '/' + encodeURIComponent(selected)
      )
      if (!alive.current) return
      setSession(latest)
      setHistory(prev =>
        prev.map(item =>
          item.id === latest.id
            ? {
                ...item,
                state: latest.state,
                round: latest.round,
                ai_turn_count: latest.ai_turn_count,
                human_turn_count: latest.human_turn_count,
                has_conclusion: Boolean(latest.conclusion),
                updated_at: latest.updated_at,
              }
            : item
        )
      )
    } catch (e) {
      if (alive.current) {
        setError(e instanceof Error ? e.message : '刷新圆桌状态失败')
      }
    }
  }, [base, selected])

  useEffect(() => {
    alive.current = true
    void loadAll()
    return () => {
      alive.current = false
      requestSeq.current++
    }
  }, [loadAll])

  const isLive = Boolean(
    session && !session.stale && (session.state === 'running' || session.state === 'auditing')
  )
  const sessionId = session?.id || ''

  useEffect(() => {
    if (!isLive || !sessionId) return
    const streamUrl = scopedUrl(
      apiUrl('/api/mastery-paths' + base + '/' + encodeURIComponent(sessionId) + '/events')
    )
    return startVisibleEventStream({
      url: streamUrl,
      enabled: true,
      interval: 2500,
      refresh: () => {
        void refreshSession()
      },
      onMessage: () => {
        void refreshSession()
      },
    })
  }, [isLive, sessionId, base, refreshSession])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [session?.messages.length])

  useEffect(() => {
    if (!objective || session) return
    let cancelled = false
    projectRequest<RoundtableRecommendation>(
      base + '/recommend?objective_id=' + encodeURIComponent(objective)
    )
      .then(rec => {
        if (cancelled || !rec?.recommended_seats?.length) return
        setRecommendation(rec)
        if (!seatsTouched) {
          setSelectedSeats(rec.recommended_seats)
        }
      })
      .catch(() => {
        if (!cancelled) setRecommendation(null)
      })
    return () => {
      cancelled = true
    }
  }, [base, objective, session, seatsTouched])

  const points = useMemo(
    () => project?.topic.map.modules.flatMap(m => m.knowledge_points) || [],
    [project]
  )

  const matchingInquiryOptions = useMemo(() => {
    if (!objective) return inquiryOptions
    return inquiryOptions.filter(
      opt => !opt.objectiveIds.length || opt.objectiveIds.includes(objective)
    )
  }, [inquiryOptions, objective])

  useEffect(() => {
    if (!inquiryChoice) return
    const isInitialFromUrl =
      initialInquiryId &&
      initialArtifactVersion > 0 &&
      inquiryChoice === `${initialInquiryId}:${initialArtifactVersion}`
    if (isInitialFromUrl) return
    if (inquiryOptions.length && !matchingInquiryOptions.some(o => o.key === inquiryChoice)) {
      setInquiryChoice('')
    }
  }, [inquiryChoice, inquiryOptions.length, matchingInquiryOptions, initialInquiryId, initialArtifactVersion])

  const sourceById = useMemo(() => {
    const map = new Map<string, SourceItem>()
    for (const s of session?.sources || []) map.set(s.id, s)
    return map
  }, [session?.sources])

  const humanOrder = (turnId: string) =>
    (session?.messages.filter(m => m.role === 'human').findIndex(m => m.id === turnId) ?? -1) + 1

  function toggleSeat(seatId: SeatId) {
    setSeatHint('')
    setSeatsTouched(true)
    setSelectedSeats(prev => {
      if (prev.includes(seatId)) {
        if (prev.length <= 2) {
          setSeatHint('至少需保留 2 个辩论席位，才能形成多视角交锋。')
          return prev
        }
        return prev.filter(s => s !== seatId)
      }
      if (prev.length >= 3) {
        setSeatHint('每场圆桌最多选择 3 个辩论席位，请先取消一个再切换。')
        return prev
      }
      return [...prev, seatId]
    })
  }

  async function handleCreate() {
    if (!objective || selectedSeats.length < 2) return
    setBusy(true)
    setError('')
    try {
      const [inqId, inqVer] = inquiryChoice ? inquiryChoice.split(':') : ['', '0']
      const created = await projectRequest<RoundtableSession>(base, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          objective_id: objective,
          seats: selectedSeats,
          prompt: prompt.trim(),
          request_id: makeRequestId('rt-create'),
          ...(inqId ? { inquiry_id: inqId, artifact_version: Number(inqVer || 0) } : {}),
        }),
      })
      setSession(created)
      setPrompt('')
      setTargetSeat('')
      router.push(sessionRoute(created.id))
    } catch (e) {
      setError(e instanceof Error ? e.message : '开启圆桌研讨失败')
    } finally {
      setBusy(false)
    }
  }

  async function handleInterject() {
    if (!session || !interjectText.trim() || session.stale) return
    setBusy(true)
    setError('')
    try {
      const updated = await projectRequest<RoundtableSession>(
        base + '/' + encodeURIComponent(session.id) + '/interject',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            text: interjectText.trim(),
            target_seat: targetSeat || null,
            request_id: makeRequestId('rt-interj'),
          }),
        }
      )
      setSession(updated)
      setInterjectText('')
      setTargetSeat('')
    } catch (e) {
      setError(e instanceof Error ? e.message : '插话发送失败')
      await refreshSession()
    } finally {
      setBusy(false)
    }
  }

  async function handleCue() {
    if (!session || session.stale) return
    setBusy(true)
    setError('')
    try {
      const updated = await projectRequest<RoundtableSession>(
        base + '/' + encodeURIComponent(session.id) + '/cue',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ request_id: makeRequestId('rt-cue') }),
        }
      )
      setSession(updated)
    } catch (e) {
      setError(e instanceof Error ? e.message : '继续互辩失败')
      await refreshSession()
    } finally {
      setBusy(false)
    }
  }

  async function handleControl(action: 'pause' | 'resume' | 'retry' | 'finish') {
    if (!session) return
    setBusy(true)
    setError('')
    try {
      const updated = await projectRequest<RoundtableSession>(
        base + '/' + encodeURIComponent(session.id) + '/control',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action, request_id: makeRequestId('rt-' + action) }),
        }
      )
      setSession(updated)
    } catch (e) {
      setError(e instanceof Error ? e.message : '操作失败')
      await refreshSession()
    } finally {
      setBusy(false)
    }
  }

  async function handleGoToTutor() {
    if (!session || isStale) return
    setBusy(true)
    setError('')
    try {
      const packet = await projectRequest<{
        roundtable_id: string
        objective_name: string
        conclusion_version?: number
        unresolved_dissent?: string[]
        open_questions?: string[]
      }>(base + '/' + encodeURIComponent(session.id) + '/tutor-handoff', {
        method: 'POST',
      })
      const dissents =
        packet?.unresolved_dissent?.slice(0, 2) ||
        session.conclusion?.dissent.map(d => d.point).slice(0, 2) ||
        session.round_reviews?.slice(-1)[0]?.focal_disagreements?.slice(0, 2) ||
        []
      const openQuestions =
        packet?.open_questions?.slice(0, 2) ||
        session.conclusion?.open_questions?.slice(0, 2) ||
        []
      const versionNote =
        packet?.conclusion_version && packet.conclusion_version > 0
          ? `（结论卡 v${packet.conclusion_version}）`
          : ''
      const dissentNote = dissents.length
        ? `当前尚未解决的核心分歧：${dissents.join('；')}。`
        : ''
      const questionNote = openQuestions.length
        ? `待独立验证的问题：${openQuestions.join('；')}。`
        : ''
      setPendingPrompt(
        `我刚围绕「${session.objective_name}」参与了圆桌研讨${versionNote}（记录 ${session.id}）。` +
          `${dissentNote}${questionNote}` +
          '请结合本次指定圆桌的分歧与我的真实发言接着陪我梳理，不要把 AI 席位发言或圆桌结论当成我已独立掌握的证据。',
        MASTERY_OPENING_SCOPE
      )
      router.push(masterySessionRoute(pathId, 'study'))
    } catch (e) {
      setError(e instanceof Error ? e.message : '无法将本场圆桌带入陪学，请刷新重试')
      await refreshSession()
    } finally {
      setBusy(false)
    }
  }

  async function handleStartTargetedCheck() {
    if (!session || isStale) return
    setBusy(true)
    setError('')
    try {
      const res = await projectRequest<{
        pending: boolean
        session_id: string
        phase?: string
        prompt?: string
        message?: string
      }>(base + '/' + encodeURIComponent(session.id) + '/start-check', {
        method: 'POST',
      })
      if (res.pending) {
        if (res.session_id) {
          router.push(existingSessionRoute(pathId, res.session_id))
          return
        }
        setError(res.message || '当前已有未完成的核查任务，请先回到原对话继续完成。')
        return
      }
      setPendingPrompt(res.prompt || '', res.session_id ? 'mastery_path' : MASTERY_OPENING_SCOPE)
      router.push(
        res.session_id
          ? existingSessionRoute(pathId, res.session_id)
          : masterySessionRoute(pathId, res.phase === 'initial' ? 'study' : 'review')
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : '发起定向独立核查失败，请重试')
    } finally {
      setBusy(false)
    }
  }

  const isStale = Boolean(session?.stale || session?.state === 'stale')
  const completedRounds = session?.completed_round_count ?? session?.round_reviews?.length ?? 0
  const canFinish = Boolean(
    session &&
      !isStale &&
      session.state !== 'concluded' &&
      session.state !== 'auditing' &&
      (session.can_finish ?? (completedRounds > 0 && session.ai_turn_count > 0))
  )

  return (
    <LearningShell
      title="圆桌研讨"
      subtitle="AI 多席自动互辩 + 随时插话，独立审校梳理共识与分歧"
      back={false}
    >
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Link href={learningProjectRoute(pathId)} className="text-sm text-primary hover:underline">
          ← 返回项目
        </Link>
        {session && (
          <Link href={sessionRoute()} className="text-sm text-muted-foreground hover:underline">
            返回圆桌列表 / 新建研讨
          </Link>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        >
          <span>{error}</span>
          <button type="button" className={btn} onClick={() => void loadAll()}>
            刷新状态
          </button>
        </div>
      )}

      {!project && !error && <p role="status">正在读取项目…</p>}

      {project && !session && (
        <div className="mx-auto max-w-3xl space-y-6">
          <section className="space-y-5 rounded-2xl border border-border bg-card p-6">
            <div>
              <h2 className="text-xl font-semibold">开启一场多视角圆桌研讨</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                津津固定担任主持与独立审校，从封闭立场池选择 2–3
                个辩论席围绕本项目知识点交锋。你可以在任意时刻插话或 @ 指定席位；圆桌讨论不计入独立掌握证明或个人训练样本。
              </p>
            </div>

            {points.length > 0 ? (
              <>
                <label className="block text-sm font-medium">
                  研讨知识点
                  <select
                    aria-label="研讨知识点"
                    value={objective}
                    onChange={e => setObjective(e.target.value)}
                    className="mt-2 block w-full rounded-xl border border-border bg-background p-3 font-normal"
                  >
                    {points.map(pt => (
                      <option key={pt.id} value={pt.id}>
                        {pt.name}
                      </option>
                    ))}
                  </select>
                </label>

                {(matchingInquiryOptions.length > 0 || initialInquiryId) && (
                  <label className="block text-sm font-medium">
                    关联探究作品（可选）
                    <select
                      aria-label="关联探究作品（可选）"
                      value={inquiryChoice}
                      onChange={e => setInquiryChoice(e.target.value)}
                      className="mt-2 block w-full rounded-xl border border-border bg-background p-3 font-normal"
                    >
                      <option value="">不关联探究作品，直接围绕知识点与项目资料研讨</option>
                      {initialInquiryId &&
                        initialArtifactVersion > 0 &&
                        !matchingInquiryOptions.some(
                          o => o.key === `${initialInquiryId}:${initialArtifactVersion}`
                        ) && (
                          <option value={`${initialInquiryId}:${initialArtifactVersion}`}>
                            当前探究作品 · 第 {initialArtifactVersion} 版
                          </option>
                        )}
                      {matchingInquiryOptions.map(opt => (
                        <option key={opt.key} value={opt.key}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>
                )}

                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-medium">选择辩论席位（从 4 个封闭立场池任选 2–3 席）</p>
                    {recommendation && (
                      <button
                        type="button"
                        onClick={() => {
                          setSeatsTouched(false)
                          setSeatHint('')
                          setSelectedSeats(recommendation.recommended_seats)
                        }}
                        className="text-xs text-primary hover:underline"
                      >
                        采用津津推荐配置
                      </button>
                    )}
                  </div>
                  {recommendation && (
                    <div className="mt-2 rounded-xl border border-primary/25 bg-primary/5 p-3 text-xs space-y-1">
                      <p className="font-medium text-primary">
                        津津诊断推荐：{recommendation.recommended_seats.map(seatLabel).join(' + ')}
                      </p>
                      <p className="text-muted-foreground">{recommendation.reason}</p>
                    </div>
                  )}
                  <div className="mt-2 grid gap-3 sm:grid-cols-2">
                    {SEALED_SEATS.map(seat => {
                      const active = selectedSeats.includes(seat.id)
                      return (
                        <button
                          key={seat.id}
                          type="button"
                          aria-pressed={active}
                          onClick={() => toggleSeat(seat.id)}
                          className={
                            'rounded-xl border p-3 text-left transition-colors ' +
                            (active
                              ? 'border-primary bg-primary/5 ring-1 ring-primary/30'
                              : 'border-border bg-background opacity-70 hover:opacity-100')
                          }
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-sm">{seat.name}</span>
                            <span className="rounded-full bg-muted px-2 py-0.5 text-xs">
                              {active ? '已选' : '未选'}
                            </span>
                          </div>
                          <p className="mt-1.5 text-xs text-muted-foreground">{seat.description}</p>
                        </button>
                      )
                    })}
                  </div>
                  {seatHint && (
                    <p role="status" className="mt-2 text-xs text-amber-600 dark:text-amber-400">
                      {seatHint}
                    </p>
                  )}
                </div>

                <label className="block text-sm font-medium">
                  自拟争议议题（可选，留空由津津结合诊断薄弱点、历史错题与项目资料个性化提炼）
                  <textarea
                    aria-label="自拟争议议题（可选）"
                    rows={2}
                    maxLength={500}
                    value={prompt}
                    onChange={e => setPrompt(e.target.value)}
                    placeholder="例如：在哪些边界条件下这个结论会失效？两种解法各自适合什么时候用？"
                    className="mt-2 block w-full rounded-xl border border-border bg-background p-3 font-normal"
                  />
                </label>

                <button
                  type="button"
                  disabled={busy || !objective || selectedSeats.length < 2}
                  onClick={() => void handleCreate()}
                  className={btn + ' bg-primary text-primary-foreground hover:bg-primary/90'}
                >
                  {busy ? '正在开场…' : '开启圆桌研讨'}
                </button>
              </>
            ) : (
              <p className="text-sm">
                请先在项目中和津津确认学习大纲。{' '}
                <Link
                  href={masterySessionRoute(pathId, 'outline')}
                  className="text-primary underline"
                >
                  确认大纲
                </Link>
              </p>
            )}
          </section>

          {history.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-base font-semibold">历史圆桌研讨</h2>
              <ul className="space-y-2">
                {history.map(item => (
                  <li key={item.id}>
                    <Link
                      href={sessionRoute(item.id)}
                      className="block rounded-xl border border-border bg-card p-4 transition-colors hover:bg-muted/40"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-medium">{item.objective_name}</span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {item.stale && item.state !== 'stale' && (
                            <span className="rounded-full border border-amber-500/50 bg-amber-500/10 px-2.5 py-0.5 text-xs text-amber-700 dark:text-amber-300">
                              资料已更新
                            </span>
                          )}
                          <span className="rounded-full border border-border px-2.5 py-0.5 text-xs text-muted-foreground">
                            {STATE_LABELS[item.state] || item.state}
                          </span>
                        </div>
                      </div>
                      <p className="mt-1 line-clamp-2 text-sm text-muted-foreground">
                        {item.topic_question}
                      </p>
                      <p className="mt-2 text-xs text-muted-foreground">
                        席位：{item.enabled_seats.map(seatLabel).join(' · ')} · AI 发言{' '}
                        {item.ai_turn_count} 条 · 学生插话 {item.human_turn_count} 条
                      </p>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}

      {session && (
        <div className="mx-auto max-w-4xl space-y-5">
          {/* Header */}
          <header className="scroll-mt-24 space-y-3 rounded-2xl border border-border bg-card p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-lg font-semibold">{session.objective_name}</h2>
                  <span className="rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
                    {STATE_LABELS[session.state] || session.state}
                  </span>
                  {session.topic_only && (
                    <span className="rounded-full border border-border px-2.5 py-0.5 text-xs text-muted-foreground">
                      纯主题模式（无项目资料片段）
                    </span>
                  )}
                  {session.inquiry_context && (
                    <span className="rounded-full border border-border px-2.5 py-0.5 text-xs text-muted-foreground">
                      关联作品：{session.inquiry_context.title} v
                      {session.inquiry_context.artifact_version}
                    </span>
                  )}
                </div>
                <p className="text-sm text-muted-foreground">{session.topic_question}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                {(session.state === 'running' || session.state === 'auditing') && !isStale && (
                  <button
                    type="button"
                    disabled={busy}
                    className={btn}
                    onClick={() => void handleControl('pause')}
                  >
                    暂停互辩
                  </button>
                )}
                {session.state === 'paused' && !isStale && (
                  <button
                    type="button"
                    disabled={busy}
                    className={btn}
                    onClick={() => void handleControl('resume')}
                  >
                    恢复圆桌
                  </button>
                )}
                {session.state === 'failed' && !isStale && (
                  <button
                    type="button"
                    disabled={busy}
                    className={btn + ' border-amber-500 text-amber-700 dark:text-amber-300'}
                    onClick={() => void handleControl('retry')}
                  >
                    重试当前步骤
                  </button>
                )}
                {session.state !== 'concluded' && !isStale && (
                  <Tooltip
                    label={
                      canFinish
                        ? '触发独立结题审校并生成结论卡'
                        : '请先完成至少一轮完整互辩与独立审校后再生成结论卡'
                    }
                  >
                    <button
                      type="button"
                      disabled={busy || !canFinish}
                      className={btn}
                      onClick={() => void handleControl('finish')}
                    >
                      结束并生成结论卡
                    </button>
                  </Tooltip>
                )}
                {(session.state === 'paused' || session.state === 'awaiting_student') &&
                  !isStale &&
                  completedRounds > 0 && (
                    <button
                      type="button"
                      disabled={busy}
                      className={btn}
                      onClick={() => void handleGoToTutor()}
                    >
                      带分歧去问津津
                    </button>
                  )}
              </div>
            </div>

            {/* Live seat roster strip */}
            <div
              aria-label="圆桌席位列表"
              className="grid gap-2 pt-2 sm:grid-cols-2 lg:grid-cols-4"
            >
              <div
                className={
                  'rounded-xl border border-border bg-background/70 p-2.5 text-xs ' +
                  SEAT_ACCENTS.jinjin
                }
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-semibold">{session.moderator.name}</span>
                  <span className="text-muted-foreground">
                    {session.active_step?.kind === 'frame_topic'
                      ? '提炼个性化议题中…'
                      : session.active_step?.kind === 'moderate_turn'
                        ? '自主调度席位中…'
                        : session.active_step?.kind === 'round_review'
                          ? '独立核查中…'
                          : session.active_step?.kind === 'conclude_audit'
                            ? '结题审校中…'
                            : session.moderator.stance}
                  </span>
                </div>
                <p className="mt-1 text-muted-foreground">{session.moderator.description}</p>
              </div>
              {session.seats.map(seat => {
                const speaking =
                  session.state === 'running' &&
                  session.active_step?.kind === 'seat' &&
                  session.active_step.seat === seat.id
                return (
                  <div
                    key={seat.id}
                    className={
                      'rounded-xl border p-2.5 text-xs transition-colors ' +
                      (SEAT_ACCENTS[seat.id] || '') +
                      (speaking
                        ? ' border-primary bg-primary/5 ring-1 ring-primary/30'
                        : ' border-border bg-background/70')
                    }
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="font-semibold">{seat.name}</span>
                      <span className={speaking ? 'font-medium text-primary' : 'text-muted-foreground'}>
                        {speaking ? '发言中…' : seat.stance}
                      </span>
                    </div>
                    <p className="mt-1 text-muted-foreground">{seat.description}</p>
                  </div>
                )
              })}
            </div>
          </header>

          {/* Stale material banner */}
          {isStale && (
            <div
              role="alert"
              className="rounded-xl border border-amber-500/50 bg-amber-500/10 p-4 text-sm"
            >
              <p className="font-medium">项目资料或知识点已更新，本场圆桌已转为只读历史记录</p>
              <p className="mt-1 text-muted-foreground">
                为防止已撤销或旧版资料被再次发送给模型，本场圆桌不再继续生成或接受插话。你可以浏览历史记录，或基于最新资料开启新圆桌。
              </p>
              <Link
                href={sessionRoute()}
                className="mt-2 inline-block text-primary underline"
              >
                使用最新资料新建圆桌研讨 →
              </Link>
            </div>
          )}

          {/* Recoverable step error banner */}
          {session.error && !isStale && (
            <div
              role="alert"
              className="scroll-mt-24 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
            >
              <span>{session.error}</span>
              {session.state === 'failed' && (
                <button
                  type="button"
                  disabled={busy}
                  className={btn}
                  onClick={() => void handleControl('retry')}
                >
                  重试当前步骤
                </button>
              )}
            </div>
          )}

          {/* Chronological debate feed */}
          <section aria-label="圆桌研讨记录" className="space-y-4">
            {session.messages.map(msg => {
              if (msg.role === 'human') {
                return (
                  <article
                    id={'roundtable-turn-' + msg.id}
                    key={msg.id}
                    className="ml-6 scroll-mt-6 rounded-2xl border border-primary/30 bg-primary/5 p-4"
                  >
                    <div className="mb-1.5 flex flex-wrap items-center gap-2 text-xs font-medium text-primary">
                      <span>我 · 第 {humanOrder(msg.id)} 次插话</span>
                      {msg.target_seat && (
                        <span className="rounded-full bg-primary/15 px-2 py-0.5">
                          @{seatLabel(msg.target_seat)}
                        </span>
                      )}
                    </div>
                    <MarkdownRenderer content={msg.text} />
                  </article>
                )
              }

              if (msg.role === 'review') {
                return (
                  <article
                    key={msg.id}
                    className="rounded-2xl border border-emerald-500/40 bg-emerald-500/5 p-4 space-y-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-medium text-emerald-700 dark:text-emerald-300">
                      <span>
                        {msg.seat_name || '津津 · 独立核查'}（第 {msg.round || 1} 轮收束）
                      </span>
                      <span>独立于辩论席的轻核查</span>
                    </div>

                    {!!msg.corrections?.length && (
                      <div className="space-y-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
                        <p className="font-medium text-amber-800 dark:text-amber-200">
                          核查纠正提示
                        </p>
                        {msg.corrections.map((c, idx) => (
                          <div key={idx} className="space-y-0.5 text-xs">
                            <p className="font-medium">发现问题：{c.issue}</p>
                            <p className="text-muted-foreground">澄清说明：{c.clarification}</p>
                          </div>
                        ))}
                      </div>
                    )}

                    <MarkdownRenderer content={msg.text} />

                    {!!msg.focal_disagreements?.length && (
                      <div className="text-sm">
                        <p className="text-xs font-semibold text-muted-foreground">本轮核心分歧</p>
                        <ul className="mt-1 list-disc space-y-1 pl-5 text-sm">
                          {msg.focal_disagreements.map((item, idx) => (
                            <li key={idx}>{item}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {msg.next_question && (
                      <p className="rounded-xl bg-background/80 p-3 text-sm">
                        <span className="font-medium text-primary">抛给你的思考：</span>
                        {msg.next_question}
                      </p>
                    )}
                    {msg.student_invitation && (
                      <p className="rounded-xl border border-primary/20 bg-primary/5 p-3 text-xs text-foreground">
                        <span className="font-medium text-primary">邀请你表态：</span>
                        {msg.student_invitation}
                      </p>
                    )}
                  </article>
                )
              }

              const accent = SEAT_ACCENTS[msg.seat || ''] || ''
              return (
                <article
                  id={'roundtable-msg-' + msg.id}
                  key={msg.id}
                  className={'mr-4 rounded-2xl border border-border bg-card p-4 ' + accent}
                >
                  <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span className="font-semibold text-foreground">
                      {msg.seat_name || seatLabel(msg.seat)}
                    </span>
                    {msg.stance && (
                      <span className="rounded-full bg-muted px-2 py-0.5">{msg.stance}</span>
                    )}
                    {msg.round && <span>第 {msg.round} 轮</span>}
                  </div>
                  {msg.controversy_axis && (
                    <p className="mb-1.5 text-xs text-primary">
                      核心争议轴：{msg.controversy_axis}
                      {msg.diagnostic_anchor ? ` · 诊断聚焦：${msg.diagnostic_anchor}` : ''}
                    </p>
                  )}
                  {msg.moderator_focus && (
                    <p className="mb-2 rounded-lg bg-muted/50 px-2.5 py-1.5 text-xs text-muted-foreground">
                      津津点名聚焦：{msg.moderator_focus}
                    </p>
                  )}
                  {msg.stance_point && (
                    <p className="mb-2 text-sm font-semibold">{msg.stance_point}</p>
                  )}
                  <MarkdownRenderer content={msg.text} />
                  {!!msg.source_ids?.length && (
                    <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
                      {msg.source_ids.map(sid => {
                        const src = sourceById.get(sid)
                        return (
                          <span
                            key={sid}
                            className="rounded-full border border-border px-2 py-0.5"
                          >
                            资料 {sid}
                            {src ? ` · ${src.title}` : ''}
                          </span>
                        )
                      })}
                    </div>
                  )}
                </article>
              )
            })}
            <div ref={bottomRef} />
          </section>

          {isLive && (
            <p role="status" className="text-sm text-muted-foreground">
              {session.state === 'auditing'
                ? '独立结题审校器正在汇总共识、分歧、认知冲突与待验证假设…'
                : session.active_step?.kind === 'frame_topic'
                  ? '津津正在结合你的学习记录、历史错题与项目资料提炼个性化争议议题…'
                  : session.active_step?.kind === 'moderate_turn'
                    ? '津津正在根据本轮讨论走向决定下一位发言席位或邀请你表达…'
                    : session.active_step?.kind === 'round_review'
                      ? '津津正在对本轮发言执行独立轻核查与分歧收束…'
                      : session.active_step?.seat
                        ? `${seatLabel(session.active_step.seat)} 正在组织发言…`
                        : '圆桌席位正在推进发言…'}
              {' '}你可以在任意时刻直接插话或暂停（已发出的单步模型请求仍可能产生计费）。
            </p>
          )}

          {/* Composer — compact in-flow on narrow viewports so it never occludes top controls */}
          {session.state !== 'concluded' && !isStale && (
            <form
              onSubmit={e => {
                e.preventDefault()
                void handleInterject()
              }}
              className="space-y-2.5 rounded-2xl border border-border bg-background p-3 shadow-sm md:sticky md:bottom-0"
            >
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="text-muted-foreground">点名回应对象：</span>
                <button
                  type="button"
                  aria-pressed={targetSeat === ''}
                  onClick={() => setTargetSeat('')}
                  className={
                    'rounded-full border px-2.5 py-1 ' +
                    (targetSeat === ''
                      ? 'border-primary bg-primary/10 text-primary'
                      : 'border-border text-muted-foreground hover:bg-muted')
                  }
                >
                  全体席位
                </button>
                {session.enabled_seats.map(sid => (
                  <button
                    key={sid}
                    type="button"
                    aria-pressed={targetSeat === sid}
                    onClick={() => setTargetSeat(prev => (prev === sid ? '' : sid))}
                    className={
                      'rounded-full border px-2.5 py-1 ' +
                      (targetSeat === sid
                        ? 'border-primary bg-primary/10 text-primary'
                        : 'border-border text-muted-foreground hover:bg-muted')
                    }
                  >
                    @{seatLabel(sid)}
                  </button>
                ))}
              </div>

              <label className="sr-only" htmlFor="roundtable-interject">
                我的插话或观点
              </label>
              <textarea
                id="roundtable-interject"
                rows={2}
                maxLength={4000}
                value={interjectText}
                onChange={e => setInterjectText(e.target.value)}
                placeholder={
                  targetSeat
                    ? `向 @${seatLabel(targetSeat)} 提出反例、追问或你的判断…`
                    : '随时插话提出你的观点、反例或追问；若 AI 正在发言，会立刻转向回应你的插话…'
                }
                className="block w-full resize-y rounded-xl border border-border bg-card/50 p-3 text-sm outline-none focus:border-primary"
              />

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={
                    busy ||
                    (session.state !== 'awaiting_student' && session.state !== 'paused')
                  }
                  className={btn}
                  onClick={() => void handleCue()}
                >
                  继续互辩（Cue）
                </button>
                {!canFinish && session.state !== 'auditing' && (
                  <span className="text-xs text-muted-foreground">
                    完成本轮完整互辩与独立审校后可生成结论卡
                  </span>
                )}
                <button
                  type="submit"
                  disabled={busy || !interjectText.trim()}
                  className={
                    btn + ' ml-auto bg-primary text-primary-foreground hover:bg-primary/90'
                  }
                >
                  随时插话 / 发送
                </button>
              </div>
            </form>
          )}

          {/* Conclusion Card */}
          {session.conclusion && (
            <section
              aria-label="圆桌结论卡"
              className="space-y-5 rounded-2xl border border-primary/30 bg-card p-6"
            >
              <div className="space-y-1">
                <h2 className="text-xl font-semibold">圆桌结论卡</h2>
                <p className="text-sm text-muted-foreground">{session.conclusion.summary}</p>
              </div>

              <p
                role="note"
                className="rounded-xl border border-border bg-muted/50 p-3 text-xs text-muted-foreground"
              >
                {session.conclusion.disclaimer || session.disclaimer}
              </p>

              {!!session.conclusion.consensus.length && (
                <div className="space-y-3">
                  <h3 className="text-sm font-semibold text-emerald-700 dark:text-emerald-300">
                    本场共识
                  </h3>
                  {session.conclusion.consensus.map((item, idx) => (
                    <div key={idx} className="space-y-2 rounded-xl border border-border p-3 text-sm">
                      <p className="font-medium">{item.point}</p>
                      <div className="flex flex-wrap gap-2 text-xs">
                        {item.seat_stances.map((st, sIdx) => (
                          <span
                            key={sIdx}
                            className="rounded-lg bg-muted px-2 py-1 text-muted-foreground"
                          >
                            {seatLabel(st.seat)} · {POSITION_LABELS[st.position]}：{st.reason}
                          </span>
                        ))}
                      </div>
                      <div className="flex flex-wrap gap-3 text-xs">
                        {item.human_turn_ids.map(hid => (
                          <a
                            key={hid}
                            href={'#roundtable-turn-' + hid}
                            className="text-primary underline"
                          >
                            查看学生原话 {humanOrder(hid)}
                          </a>
                        ))}
                        {item.source_ids.map(sid => (
                          <span key={sid} className="text-muted-foreground">
                            资料 {sid}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {!!session.conclusion.dissent.length && (
                <div className="space-y-3">
                  <h3 className="text-sm font-semibold text-amber-700 dark:text-amber-300">
                    保留分歧与争议
                  </h3>
                  {session.conclusion.dissent.map((item, idx) => (
                    <div key={idx} className="space-y-2 rounded-xl border border-border p-3 text-sm">
                      <p className="font-medium">{item.point}</p>
                      <div className="flex flex-wrap gap-2 text-xs">
                        {item.seat_stances.map((st, sIdx) => (
                          <span
                            key={sIdx}
                            className="rounded-lg bg-muted px-2 py-1 text-muted-foreground"
                          >
                            {seatLabel(st.seat)} · {POSITION_LABELS[st.position]}：{st.reason}
                          </span>
                        ))}
                      </div>
                      <div className="flex flex-wrap gap-3 text-xs">
                        {item.human_turn_ids.map(hid => (
                          <a
                            key={hid}
                            href={'#roundtable-turn-' + hid}
                            className="text-primary underline"
                          >
                            查看学生原话 {humanOrder(hid)}
                          </a>
                        ))}
                        {item.source_ids.map(sid => (
                          <span key={sid} className="text-muted-foreground">
                            资料 {sid}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {!!session.conclusion.cognitive_conflicts?.length && (
                <div className="space-y-2.5">
                  <h3 className="text-sm font-semibold text-violet-700 dark:text-violet-300">
                    核心认知冲突
                  </h3>
                  {session.conclusion.cognitive_conflicts.map((conflict, idx) => (
                    <div key={idx} className="space-y-1.5 rounded-xl border border-border p-3 text-sm">
                      <p className="text-xs text-muted-foreground">
                        观点 A：{conflict.claim_a}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        观点 B：{conflict.claim_b}
                      </p>
                      {conflict.learner_position && (
                        <p className="text-xs font-medium text-primary">
                          你的当前判断：{conflict.learner_position}
                        </p>
                      )}
                      <p className="text-xs">{conflict.why_it_matters}</p>
                    </div>
                  ))}
                </div>
              )}

              {!!session.conclusion.hypotheses_to_verify?.length && (
                <div className="space-y-2.5">
                  <h3 className="text-sm font-semibold text-sky-700 dark:text-sky-300">
                    待独立核查验证的假设
                  </h3>
                  {session.conclusion.hypotheses_to_verify.map((hyp, idx) => (
                    <div key={idx} className="space-y-1 rounded-xl border border-border p-3 text-sm">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-medium">{hyp.hypothesis}</span>
                        <span className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">
                          {EVIDENCE_KIND_LABELS[hyp.suggested_evidence_kind] ||
                            hyp.suggested_evidence_kind}
                        </span>
                      </div>
                      <p className="text-xs text-muted-foreground">
                        检验重点：{hyp.verification_focus}
                      </p>
                    </div>
                  ))}
                </div>
              )}

              {!!session.conclusion.open_questions.length && (
                <div>
                  <h3 className="text-sm font-semibold">待独立核查的问题</h3>
                  <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                    {session.conclusion.open_questions.map((q, idx) => (
                      <li key={idx}>{q}</li>
                    ))}
                  </ul>
                </div>
              )}

              {!!session.sources.length && !isStale && (
                <details className="rounded-xl border border-border p-3 text-sm">
                  <summary className="cursor-pointer font-medium">
                    查看本场引用的项目资料片段（{session.sources.length} 段）
                  </summary>
                  <div className="mt-3 space-y-2">
                    {session.sources.map(src => (
                      <div key={src.id} className="rounded-lg bg-muted/40 p-2.5 text-xs">
                        <p className="font-medium">
                          {src.id} · {src.title}
                        </p>
                        {src.excerpt && (
                          <p className="mt-1 whitespace-pre-wrap text-muted-foreground">
                            {src.excerpt}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                </details>
              )}

              <div className="flex flex-wrap gap-3 pt-1">
                {!isStale && (
                  <button
                    type="button"
                    disabled={busy}
                    className={btn + ' bg-primary text-primary-foreground hover:bg-primary/90'}
                    onClick={() => void handleStartTargetedCheck()}
                  >
                    生成针对分歧的独立核查
                  </button>
                )}
                <Link
                  href={scopedUrl(
                    '/learning/projects/' +
                      encodeURIComponent(pathId) +
                      '/checks?objective=' +
                      encodeURIComponent(session.objective_id)
                  )}
                  className={btn}
                >
                  进入独立核查
                </Link>
                {!isStale && (
                  <button
                    type="button"
                    disabled={busy}
                    className={btn}
                    onClick={() => void handleGoToTutor()}
                  >
                    带分歧去问津津
                  </button>
                )}
              </div>
            </section>
          )}
        </div>
      )}
    </LearningShell>
  )
}
