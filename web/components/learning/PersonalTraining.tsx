'use client'
import { decisionLabel } from './DiagnosticAgent'
import { useEffect, useRef, useState } from 'react'
import { projectRequest, projectEndpoint } from '@/lib/learning-project-api'
type Metrics = { log_loss: number | null; brier: number | null; n: number }
type Run = {
  id: string
  status: string
  created_at: number
  reason: string
  n: number
  sequences: number
  validation_metrics?: Metrics
  baseline_metrics?: Metrics
  parameters: Record<string, number>
  activated: boolean
  readiness?: { fit_rows?: number; holdout_rows?: number }
  baseline_run_id?: string | null
  source_revision?: number
  snapshot_id?: string
}
type Readiness = {
  ready: boolean
  usable_rows: number
  usable_sequences: number
  fit_rows?: number
  holdout_rows?: number
  rows_shortfall?: number
  sequences_shortfall?: number
  sparse_rows: number
  problems: string[]
  quality: { eligible: number; excluded: number; exclusions: Record<string, number> }
}
type Job = {
  id: string
  status: string
  error?: string
  planning?: { action: string; reason: string; status?: string }
  source_revision: number
}
const statuses: Record<string, string> = {
  insufficient_data: '数据不足',
  validated_candidate: '候选参数通过验证',
  rejected: '保留原参数',
  failed: '训练未收敛',
  stale_snapshot: '项目已变化，未应用本次训练',
}
type Props = { pathId: string; revision: number; eligible: number; onUpdated?: () => void }
export default function PersonalTraining(props: Props) {
  return <TrainingPanel key={props.pathId} {...props} />
}
function TrainingPanel({ pathId, revision, eligible, onUpdated }: Props) {
  const [jobs, setJobs] = useState<Job[]>([]),
    [runs, setRuns] = useState<Run[]>([]),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('')
  const [readiness, setReadiness] = useState<Readiness | null>(null)
  const [readinessError, setReadinessError] = useState('')
  const [ready, setReady] = useState(false),
    [loadError, setLoadError] = useState(''),
    [refresh, setRefresh] = useState(0)
  const loadVersion = useRef(0)
  const endpoint = projectEndpoint(pathId) + '/diagnosis/training'
  const lastCompleted = useRef<string | null>(null)
  useEffect(() => {
    const done = jobs.find(j => j.status === 'completed')
    if (lastCompleted.current === null) {
      if (ready) lastCompleted.current = done?.id ?? ''
      return
    }
    if (done && lastCompleted.current !== done.id) {
      lastCompleted.current = done.id
      onUpdated?.()
    }
  }, [jobs, onUpdated, ready])
  const pending = jobs.some(j => j.status === 'queued' || j.status === 'running')
  useEffect(() => {
    let alive = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const version = ++loadVersion.current
    async function poll() {
      try {
        const [models, tasks] = await Promise.all([
          projectRequest<Run[]>(endpoint),
          projectRequest<Job[]>(endpoint + '/jobs'),
        ])
        if (alive && version === loadVersion.current) {
          setRuns(models)
          setJobs(tasks)
          setReady(true)
          setLoadError('')
        }
      } catch (e) {
        if (alive && version === loadVersion.current)
          setLoadError(e instanceof Error ? e.message : String(e))
      } finally {
        if (alive && version === loadVersion.current && pending)
          timer = setTimeout(() => void poll(), 3000)
      }
    }
    void poll()
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [endpoint, pending, refresh])
  useEffect(() => {
    let alive = true
    setReadiness(null)
    projectRequest<Readiness>(endpoint + '/readiness')
      .then(value => {
        if (alive && !Array.isArray(value)) {
          setReadiness(value)
          setReadinessError('')
        }
      })
      .catch(e => {
        if (alive) setReadinessError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      alive = false
    }
  }, [endpoint, revision, refresh])
  async function train() {
    loadVersion.current++
    setBusy(true)
    setError('')
    try {
      const job = await projectRequest<Job>(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source_revision: revision }),
      })
      setJobs(old => [job, ...old.filter(j => j.id !== job.id)])
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      setRefresh(n => n + 1)
    }
  }
  async function retry(id: string) {
    loadVersion.current++
    setBusy(true)
    setError('')
    try {
      const job = await projectRequest<Job>(
        endpoint + '/jobs/' + encodeURIComponent(id) + '/retry',
        { method: 'POST' }
      )
      setJobs(old => old.map(j => (j.id === id ? job : j)))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      setRefresh(n => n + 1)
    }
  }
  async function rollback(id: string) {
    loadVersion.current++
    setBusy(true)
    setError('')
    try {
      await projectRequest(endpoint + '/rollback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ run_id: id }),
      })
      setRuns(await projectRequest<Run[]>(endpoint))
      onUpdated?.()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
      setRefresh(n => n + 1)
    }
  }
  return (
    <section className="rounded-2xl border border-border bg-card p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold">个人诊断模型</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            只使用本人当前项目的独立作答，按时间顺序验证。当前可纳入 {eligible} 条。
          </p>
        </div>
        <button
          disabled={busy || pending || !ready || !!loadError}
          onClick={() => void train()}
          className="rounded-full bg-primary px-5 py-2 text-sm text-primary-foreground disabled:opacity-50"
        >
          {!ready ? '正在读取训练状态…' : busy || pending ? '训练与规划进行中…' : '训练并更新诊断'}
        </button>
      </div>
      <p className="mt-3 text-xs text-muted-foreground">
        只更新个人 BKT 参数。历史数学试卷和题库练习单独记录。数据不足时保留原参数，津津仍可评估计划。
      </p>
      {readinessError && (
        <p role="note" className="mt-3 text-sm text-muted-foreground">
          暂时无法读取训练准备情况。{readinessError}
          <button className="ml-2 underline" onClick={() => setRefresh(n => n + 1)}>重新读取准备情况</button>
        </p>
      )}
      {readiness && (
        <div className="mt-4 rounded-xl border border-border p-4 text-sm">
          <h3 className="font-medium">
            {readiness.ready ? '数据已达到拟合门槛，仍需验证效果' : '训练数据准备情况'}
          </h3>
          <p className="mt-2">
            合格记录 {readiness.quality.eligible} 条，其中有效长序列 {readiness.usable_sequences}{' '}
            个，共 {readiness.usable_rows} 条。另有 {readiness.sparse_rows} 条短序列记录继续积累。
          </p>
          {readiness.fit_rows !== undefined && (
            <div className="mt-3 rounded-lg bg-muted/60 p-3">
              <p>按时间预分组 · 前段拟合 {readiness.fit_rows} 条 · 后段验证 {readiness.holdout_rows} 条</p>
              <p className="mt-1 text-xs text-muted-foreground">
                同一知识点、能力、题型和评分规则的作答组成一个序列。每个有效序列最后约两成留作验证。
              </p>
              {!!readiness.rows_shortfall && <p className="mt-2">距总量门槛还差 {readiness.rows_shortfall} 条有效序列记录。</p>}
              {!!readiness.sequences_shortfall && <p>还需 {readiness.sequences_shortfall} 个至少有 10 条作答的序列。</p>}
            </div>
          )}
          {readiness.problems.map(problem => (
            <p key={problem} className="mt-2">
              {problem}
            </p>
          ))}
          <details className="mt-3">
            <summary className="cursor-pointer">为什么有些学习记录暂不参与训练？</summary>
            <p className="mt-2">
              受助作答、模型评分、来源不明或模拟记录仍可用于回顾，不能冒充已核验的独立正误标签。
            </p>
            {Object.entries(readiness.quality.exclusions).map(([reason, count]) => (
              <p key={reason} className="mt-2">
                {reason} · {count} 条
              </p>
            ))}
          </details>
          <p className="mt-3 text-muted-foreground">
            按学习需要完成新任务和到期核查即可，无须刷题或故意答错来凑训练数量。
          </p>
        </div>
      )}
      {!readiness && eligible < 50 && (
        <div role="note" className="mt-4 rounded-xl bg-muted/50 p-4 text-sm">
          <p className="font-medium">目前优先继续学习，暂不适合更新个人参数</p>
          <p className="mt-2">
            当前 {eligible} 条合格记录；训练至少需要 50 条、两个有效序列且每个序列至少 10
            次作答，并包含正误。数据不足不代表你没有掌握。
          </p>
          <p className="mt-2">
            仍可点击按钮检查：系统保留原参数，并由津津判断是否需要调整学习计划。
          </p>
        </div>
      )}
      {loadError && (
        <div role="alert" className="mt-3 text-sm text-destructive">
          {loadError}
          <button
            className="ml-3 rounded-lg border border-border px-3 py-1"
            onClick={() => setRefresh(n => n + 1)}
          >
            重新读取训练状态
          </button>
        </div>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error}
        </p>
      )}
      <div aria-live="polite">
        {jobs.map(job => (
          <div key={job.id} className="mt-3 rounded-xl bg-muted/50 p-3 text-sm">
            <p>
              {(
                {
                  queued: '任务已排队',
                  running: '正在训练或调整计划',
                  completed: '训练与规划已完成',
                  failed: '任务未完成，请查看原因',
                } as Record<string, string>
              )[job.status] || job.status}
            </p>
            {job.planning && (
              <p className="mt-1">
                {job.planning.action === 'keep' ? '保留当前计划' : '已调整学习顺序'}：
                {job.planning.reason}
                {job.planning.status && <span className="mt-1 block text-xs">{decisionLabel(job.planning.status)}</span>}
              </p>
            )}
            {job.error && <p className="mt-1 text-destructive">{job.error}</p>}
            {job.status === 'failed' && (
              <button
                disabled={busy}
                className="mt-2 rounded-full border border-border px-3 py-1"
                onClick={() => void retry(job.id)}
              >
                重试任务
              </button>
            )}
          </div>
        ))}
        {ready && !loadError && !runs.length && (
          <p className="py-6 text-sm text-muted-foreground">暂无训练记录，诊断仍采用默认参数。</p>
        )}
        {runs.map(run => (
          <article key={run.id} className="mt-4 rounded-xl border border-border p-4">
            <div className="flex flex-wrap justify-between gap-2">
              <strong>{statuses[run.status] || run.status}</strong>
              <span className="text-xs text-muted-foreground">
                {new Date(run.created_at * 1000).toLocaleString()}
              </span>
            </div>
            <p className="mt-2 text-sm">{run.reason}</p>
            <p className="mt-2 text-xs text-muted-foreground">
              {run.n} 条记录 · {run.sequences} 个序列 ·{' '}
              {run.activated ? '已启用' : '未启用候选参数'}
            </p>
            {run.validation_metrics && (
              <p className="mt-2 text-xs text-muted-foreground">
                前段拟合 {run.readiness?.fit_rows ?? run.n - run.validation_metrics.n} 条，后段验证 {run.validation_metrics.n} 条。
                同一批验证题上，Log loss 需降低且 Brier 不能升高。指标反映预测误差，不能证明教学效果。
              </p>
            )}
            {run.validation_metrics && (
              <div className="mt-3 grid grid-cols-2 gap-3">
                {(
                  [
                    ['Log loss', 'log_loss'],
                    ['Brier', 'brier'],
                  ] as const
                ).map(([name, key]) => (
                  <div key={key} className="rounded-lg bg-muted p-3">
                    <p className="text-xs">{name}（越低越好）</p>
                    <p className="mt-1 font-medium">
                      {run.baseline_metrics?.[key]?.toFixed(4)} →{' '}
                      {run.validation_metrics?.[key]?.toFixed(4)}
                    </p>
                  </div>
                ))}
              </div>
            )}
            {run.activated && (
              <button
                disabled={busy || pending}
                onClick={() => void rollback(run.id)}
                className="mt-3 rounded-full border border-border px-4 py-2 text-sm disabled:opacity-50"
              >
                回退到上一模型
              </button>
            )}
            <details className="mt-3 text-xs">
              <summary className="cursor-pointer">参数与版本</summary>
              <p>项目版本 {run.source_revision ?? '未记录'} · 快照 {run.snapshot_id ?? '未记录'}</p>
              <p>对照模型 {run.baseline_run_id === null ? '默认参数' : run.baseline_run_id ?? '未记录'}</p>
              <pre className="mt-2 whitespace-pre-wrap">
                {JSON.stringify({ id: run.id, parameters: run.parameters }, null, 2)}
              </pre>
            </details>
          </article>
        ))}
      </div>
    </section>
  )
}
