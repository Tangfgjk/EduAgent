'use client'
import Link from 'next/link'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useParams, useRouter, useSearchParams } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { LearningShell } from './LearningShell'
import InquiryContractEditor, { blankInquiry } from './InquiryContractEditor'
import MarkdownRenderer from '@/components/common/MarkdownRenderer'
import { projectEndpoint, projectRequest, learningProjectRoute } from '@/lib/learning-project-api'
import {
  type InquiryData,
  type InquiryJob,
  inquiryButton as button,
  inquiryInput as input,
  newInquiryId,
} from '@/lib/inquiry-types'
import { scopedUrl } from '@/lib/workspace-scope'
import { masterySessionRoute, MASTERY_OPENING_SCOPE } from '@/lib/mastery-mode'
import { setPendingPrompt } from '@/lib/pending-prompt'
import { masterySessionRoute as sourceConversationRoute } from '@/lib/learning-routes'

export default function InquiryWorkspace() {
  const { pathId } = useParams<{ pathId: string }>()
  return <Workspace key={pathId} pathId={pathId} />
}
function Workspace({ pathId }: { pathId: string }) {
  const { i18n } = useTranslation(),
    router = useRouter(),
    search = useSearchParams()
  const tr = (zh: string, en: string) => (i18n.language.startsWith('zh') ? zh : en)
  const [data, setData] = useState<InquiryData | null>(null),
    [jobs, setJobs] = useState<InquiryJob[]>([])
  const [error, setError] = useState(''),
    [jobError, setJobError] = useState(''),
    [notice, setNotice] = useState(''),
    [busy, setBusy] = useState(false)
  const [prompt, setPrompt] = useState(''),
    [creating, setCreating] = useState(false),
    [editing, setEditing] = useState(false)
  const [tab, setTab] = useState('work'),
    [content, setContent] = useState(''),
    [values, setValues] = useState(''),
    [origin, setOrigin] = useState('learner_reported'),
    [note, setNote] = useState(''),
    [sources, setSources] = useState<string[]>([])
  const [dirty, setDirty] = useState(false),
    [historical, setHistorical] = useState(0),
    [editBase, setEditBase] = useState(0)
  const dirtyRef = useRef(false),
    generation = useRef(0),
    wantedJob = useRef(''),
    currentTask = useRef(search.get('task') || ''),
    currentVersion = useRef(0)
  const mutation = useRef(0)
  const retry = useRef<{ body: string; id: string } | null>(null)
  const base = projectEndpoint(pathId) + '/inquiry'
  const task = data?.task,
    spec = task?.contract?.spec || task?.proposal
  const milestone =
    spec?.milestones.find(m => m.id === task?.current_milestone) || spec?.milestones[0]
  const artifact = task?.artifact,
    active = task?.state === 'active' && !!task.contract
  const markDirty = () => {
    dirtyRef.current = true
    setDirty(true)
    setNotice('')
  }
  function adopt(value: InquiryData, keepDraft = false) {
    setData(value)
    currentTask.current = value.task?.id || ''
    if (!keepDraft || !dirtyRef.current) {
      const a = value.task?.artifact
      setContent(a?.content || '')
      setValues(
        Object.entries(a?.values || {})
          .map(([k, v]) => k + '=' + v)
          .join('\n')
      )
      setSources(a?.source_ids || [])
      setOrigin(
        a?.contribution === 'ai_generated' ? 'mixed' : a?.contribution || 'learner_reported'
      )
      setNote('')
      setEditBase(a?.version || 0)
      dirtyRef.current = false
      setDirty(false)
    }
  }
  const load = useCallback(
    async (id = currentTask.current, version = currentVersion.current) => {
      const token = ++generation.current
      try {
        const value = await projectRequest<InquiryData>(
          base + '?task_id=' + encodeURIComponent(id) + '&artifact_version=' + version
        )
        if (token !== generation.current) return
        adopt(value, true)
        setError('')
      } catch (e) {
        if (token === generation.current) setError(e instanceof Error ? e.message : String(e))
      }
      // The draft ref makes refresh preserve unsaved work.
      // eslint-disable-next-line react-hooks/exhaustive-deps
    },
    [base]
  )
  useEffect(() => {
    void load()
    return () => {
      generation.current++
      mutation.current++
    }
  }, [load])
  useEffect(() => {
    let alive = true,
      timer: ReturnType<typeof setTimeout> | undefined,
      inFlight = false
    async function poll() {
      if (inFlight) return
      inFlight = true
      try {
        const list = await projectRequest<InquiryJob[]>(base + '/jobs')
        if (!alive) return
        setJobs(list)
        setJobError('')
        const awaited = list.find(j => j.id === wantedJob.current)
        if (awaited?.status === 'completed') {
          wantedJob.current = ''
          if (
            dirtyRef.current &&
            awaited.result_task_id &&
            awaited.result_task_id !== currentTask.current
          ) {
            setNotice(
              tr(
                '新任务建议已保存，请先保存当前草稿后再切换。',
                'New task proposal saved; save your current draft before switching.'
              )
            )
            return
          }
          setCreating(false)
          currentVersion.current = 0
          setHistorical(0)
          await load(awaited.result_task_id || currentTask.current, 0)
          setNotice(tr('智能体建议或评审已保存。', 'Agent proposal or review saved.'))
        }
        if (
          alive &&
          list.some(j => j.status === 'queued' || j.status === 'running') &&
          !document.hidden
        )
          timer = setTimeout(() => void poll(), 4000)
      } catch (e) {
        if (alive) setJobError(e instanceof Error ? e.message : String(e))
      } finally {
        inFlight = false
      }
    }
    void poll()
    const visible = () => {
      if (!document.hidden) {
        clearTimeout(timer)
        void poll()
      } else clearTimeout(timer)
    }
    document.addEventListener('visibilitychange', visible)
    return () => {
      alive = false
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', visible)
    }
    // Learner actions refresh jobs; hidden pages stop polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base, busy, load])
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (!dirtyRef.current) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [])
  async function action(body: Record<string, unknown>) {
    if (!data || busy) return false
    const token = ++mutation.current
    generation.current++
    const payload = {
      ...body,
      source_revision: data.source_revision,
      task_id: body.task_id ?? task?.id ?? '',
    }
    const serialized = JSON.stringify(payload)
    if (retry.current?.body !== serialized) retry.current = { body: serialized, id: newInquiryId() }
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const value = await projectRequest<InquiryData>(base, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...payload, request_id: retry.current.id }),
      })
      if (token !== mutation.current) return false
      generation.current++
      currentVersion.current = 0
      setHistorical(0)
      adopt(value)
      retry.current = null
      setNotice(tr('已保存，可稍后回来继续。', 'Saved. You can return later.'))
      return true
    } catch (e) {
      if (token === mutation.current) setError(e instanceof Error ? e.message : String(e))
      return false
    } finally {
      if (token === mutation.current) setBusy(false)
    }
  }
  async function startJob(kind: 'plan' | 'review') {
    if (!data || busy) return
    if (dirtyRef.current) {
      setError(tr('请先保存或放弃草稿，再交给智能体。', 'Save or discard your draft first.'))
      return
    }
    setBusy(true)
    setError('')
    try {
      const j = await projectRequest<InquiryJob>(base + '/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          source_revision: data.source_revision,
          request_id: newInquiryId('job'),
          kind,
          task_id: kind === 'plan' && creating ? '' : task?.id || '',
          artifact_version: artifact?.version || 0,
          prompt,
        }),
      })
      wantedJob.current = j.id
      setJobs(old => [j, ...old.filter(v => v.id !== j.id)])
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  async function jobControl(job: InquiryJob, mode: 'cancel' | 'retry') {
    setBusy(true)
    setError('')
    try {
      const saved = await projectRequest<InquiryJob>(base + '/jobs/' + job.id, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: mode }),
      })
      if (mode === 'retry') wantedJob.current = saved.id
      setJobs(old => old.map(j => (j.id === saved.id ? saved : j)))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  function protectDraft() {
    if (!dirtyRef.current) return false
    setError(
      tr(
        '当前草稿尚未保存，请先保存，或放弃未保存修改。',
        'Save your draft or discard unsaved changes first.'
      )
    )
    return true
  }
  async function switchTask(id: string) {
    if (protectDraft()) return
    currentVersion.current = 0
    setHistorical(0)
    setEditing(false)
    setCreating(false)
    if (await action({ action: 'focus', task_id: id }))
      router.replace(
        scopedUrl(
          '/learning/projects/' +
            encodeURIComponent(pathId) +
            '/inquiry?task=' +
            encodeURIComponent(id)
        )
      )
  }
  async function save() {
    const parsed: Record<string, string> = {}
    try {
      for (const line of values.split('\n').filter(v => v.trim())) {
        const pair = line.split('=')
        if (pair.length !== 2 || !pair[0].trim() || !pair[1].trim())
          throw new Error(tr('数值请按“编号=数值”逐行填写。', 'Enter one name=value per line.'))
        if (pair[0].trim() in parsed)
          throw new Error(tr('数值字段编号不能重复。', 'Numerical field names must be unique.'))
        parsed[pair[0].trim()] = pair[1].trim()
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      return
    }
    await action({
      action: 'save',
      milestone_id: milestone?.id,
      parent_version: editBase,
      content,
      values: parsed,
      contribution: origin,
      reason: note,
      source_ids: sources,
    })
  }
  async function activity(kind: string) {
    if (!artifact || !data || !task || protectDraft()) return
    const objective = milestone?.objective_ids[0] || ''
    if (['teach_ai', 'check', 'classroom'].includes(kind) && !objective) {
      setError(
        tr(
          '先在契约中关联本阶段知识点，或直接与津津讨论。',
          'Link an objective first, or discuss with your tutor.'
        )
      )
      return
    }
    setBusy(true)
    setError('')
    try {
      await projectRequest(base + '/activity', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          source_revision: data.source_revision,
          request_id: newInquiryId('activity'),
          task_id: task.id,
          artifact_version: artifact.version,
          kind,
          objective_id: objective,
        }),
      })
      const prefix = '/learning/projects/' + encodeURIComponent(pathId),
        query =
          '?objective=' +
          encodeURIComponent(objective) +
          '&inquiry_id=' +
          encodeURIComponent(task.id) +
          '&artifact_version=' +
          artifact.version
      if (kind === 'classroom') {
        router.push(scopedUrl(prefix + '/classroom' + query))
        return
      }
      if (kind === 'teach_ai') {
        router.push(scopedUrl(prefix + '/teach-ai' + query))
        return
      }
      if (kind === 'check') {
        router.push(scopedUrl(prefix + '/checks' + query))
        return
      }
      const intentions: Record<string, string> = {
        tutoring: '陪我推进当前里程碑，先读任务和作品，解释下一步及理由。',
        hint: '给一个方向提示，先不要代写整份作品。',
        example: '给一个相近但不同的例子，再让我修改自己的作品。',
        review: '围绕作品追问一个理由，不把作品完成当作个人已掌握。',
      }
      setPendingPrompt(
        '探究任务 ' + task.id + '，作品版本 ' + artifact.version + '。' + intentions[kind],
        MASTERY_OPENING_SCOPE
      )
      router.push(masterySessionRoute(pathId, data.objectives.length ? 'study' : 'outline'))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  function download() {
    if (!artifact || !spec) return
    const text =
      '# ' +
      spec.title +
      '\n\n' +
      artifact.content +
      '\n\n' +
      Object.entries(artifact.values)
        .map(([k, v]) => k + ' = ' + v)
        .join('\n') +
      '\n\n' +
      tr('作品版本', 'Artifact version') +
      ': ' +
      artifact.version +
      ' · ' +
      artifact.contribution
    const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' })),
      a = document.createElement('a')
    a.href = url
    a.download = 'inquiry-' + task?.id + '-v' + artifact.version + '.md'
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const labels: Record<string, string> = {
    draft: tr('待确认任务', 'Draft task'),
    active: tr('进行中', 'Active'),
    paused: tr('已暂停', 'Paused'),
    completed: tr('已结束，能力另行确认', 'Ended; ability checked separately'),
    archived: tr('已归档', 'Archived'),
    learner_reported: tr('本人填写（自述）', 'Learner authored (self-report)'),
    ai_generated: tr('AI生成', 'AI generated'),
    mixed: tr('混合贡献', 'Mixed'),
    imported: tr('外部导入', 'Imported'),
    unknown: tr('尚不能确认', 'Unknown'),
    met: tr('本项符合', 'Met'),
    revise: tr('建议修改', 'Revision needed'),
    inconclusive: tr('依据尚不足', 'Evidence insufficient'),
    suggested_ready: tr('模型建议作品可用，仍需核实', 'Model suggests ready; verify further'),
    checked: tr('所填数值通过检查', 'Entered values checked'),
    needs_revision: tr('作品仍需修改', 'Artifact needs revision'),
    queued: tr('已排队', 'Queued'),
    running: tr('正在处理', 'Running'),
    failed: tr('未完成，可重试', 'Failed; retry available'),
    cancelled: tr('已取消', 'Cancelled'),
  }
  const histories = task?.artifact_history.filter(a => a.milestone_id === milestone?.id) || []
  const nextDecision = task?.decisions
    .filter(d => d.contract_version === task.contract?.version)
    .at(-1)
  const pending = jobs.some(j => j.status === 'queued' || j.status === 'running')
  return (
    <LearningShell
      title={tr('探究任务', 'Inquiry workspace')}
      subtitle={data?.project_name || ''}
      back={false}
    >
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <Link href={learningProjectRoute(pathId)} className="text-sm text-primary underline">
          {tr('返回学习项目', 'Back to project')}
        </Link>
        <div className="flex flex-wrap gap-2">
          {!!data?.tasks.length && (
            <select
              aria-label={tr('选择探究任务', 'Select inquiry task')}
              value={task?.id || ''}
              disabled={busy}
              onChange={e => void switchTask(e.target.value)}
              className={button + ' max-w-64 bg-background'}
            >
              {data.tasks.map(r => (
                <option key={r.id} value={r.id}>
                  {r.title} · {labels[r.state]}
                </option>
              ))}
            </select>
          )}
          <button
            className={button}
            disabled={busy}
            onClick={() => {
              if (!protectDraft()) {
                setCreating(true)
                setEditing(false)
                setPrompt('')
              }
            }}
          >
            {tr('新建任务', 'New task')}
          </button>
          <button className={button} disabled={busy} onClick={() => void load()}>
            {tr('刷新（保留草稿）', 'Refresh (keep draft)')}
          </button>
        </div>
      </div>
      {error && (
        <p
          role="alert"
          className="mb-4 rounded-xl border border-destructive/30 p-3 text-sm text-destructive"
        >
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="mb-4 rounded-xl bg-primary/5 p-3 text-sm">
          {notice}
        </p>
      )}
      {jobError && (
        <p className="mb-4 text-sm text-muted-foreground">
          {tr(
            '智能体任务暂不可用；仍可编辑保存作品。',
            'Agent jobs unavailable; you can still edit and save.'
          )}{' '}
          {jobError}
        </p>
      )}
      {jobs
        .filter(j => j.status !== 'completed' || j.id === wantedJob.current)
        .slice(0, 3)
        .map(j => (
          <div
            key={j.id}
            className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border p-3 text-sm"
          >
            <p>
              {j.kind === 'plan'
                ? tr('任务设计', 'Task design')
                : tr('作品评审', 'Artifact review')}{' '}
              · {labels[j.status] || j.status}
              {j.error ? ' · ' + j.error : ''}
            </p>
            <button
              className={button}
              disabled={busy}
              onClick={() =>
                void jobControl(
                  j,
                  j.status === 'queued' || j.status === 'running' ? 'cancel' : 'retry'
                )
              }
            >
              {j.status === 'queued' || j.status === 'running'
                ? tr('取消', 'Cancel')
                : tr('重试', 'Retry')}
            </button>
          </div>
        ))}
      {!data && !error && (
        <p role="status">{tr('正在读取任务工作区…', 'Loading inquiry workspace…')}</p>
      )}
      {data && (creating || !task) && !editing && (
        <section className="mx-auto max-w-3xl rounded-2xl border border-border bg-card p-6">
          <h2 className="text-2xl font-semibold">
            {tr('用知识完成一件有意义的作品', 'Use knowledge to create something meaningful')}
          </h2>
          <p className="mt-3 text-sm text-muted-foreground">
            {tr(
              '说明想解决的问题。津津建议里程碑，你来确认；也可以自己制定。资料可选，不必先学完所有章节。',
              'Describe a problem. Your tutor proposes milestones for you to confirm, or you can plan them yourself. Materials are optional; you need not study every chapter first.'
            )}
          </p>
          <label className="mt-5 block text-sm">
            {tr('想解决什么问题？', 'What problem would you like to solve?')}
            <textarea
              rows={4}
              maxLength={3000}
              value={prompt}
              onChange={e => setPrompt(e.target.value)}
              className={input}
            />
          </label>
          <div className="mt-4 flex flex-wrap gap-3">
            <button
              disabled={busy || pending || !prompt.trim()}
              className={button + ' bg-primary text-primary-foreground'}
              onClick={() => void startJob('plan')}
            >
              {tr('请津津设计任务', 'Ask the tutor to design a task')}
            </button>
            <button
              disabled={busy}
              className={button}
              onClick={() => {
                setCreating(true)
                setEditing(true)
              }}
            >
              {tr('自己制定任务', 'Design my own task')}
            </button>
            {task && (
              <button className={button} onClick={() => setCreating(false)}>
                {tr('返回当前任务', 'Return to task')}
              </button>
            )}
          </div>
        </section>
      )}
      {data && editing && (
        <InquiryContractEditor
          key={creating ? 'new' : task?.id || 'new'}
          initial={
            creating || !task
              ? blankInquiry(tr)
              : task.proposal || task.contract?.spec || blankInquiry(tr)
          }
          objectives={data.objectives}
          busy={busy}
          tr={tr}
          onCancel={() => {
            setEditing(false)
            setCreating(false)
          }}
          onSave={async value => {
            const saved = await action({
              action: 'confirm',
              spec: value,
              task_id: creating ? '' : task?.id || '',
            })
            if (saved) {
              setEditing(false)
              setCreating(false)
            }
          }}
        />
      )}
      {data && task && !creating && !editing && (
        <>
          <header className="mb-5 rounded-2xl border border-border bg-card p-5">
            <div className="flex flex-wrap justify-between gap-3">
              <div>
                <p className="text-xs text-primary">
                  {labels[task.state]}
                  {task.contract
                    ? ' · ' + tr('契约版本', 'Contract version') + ' ' + task.contract.version
                    : ''}
                </p>
                <h1 className="mt-2 text-2xl font-semibold">{spec?.title}</h1>
              </div>
              <button
                className={button}
                disabled={busy || dirty || task.state === 'archived'}
                onClick={() => setEditing(true)}
              >
                {task.contract
                  ? tr('调整任务标准', 'Edit criteria')
                  : tr('修改并确认任务', 'Edit and confirm task')}
              </button>
            </div>
            <p className="mt-3 whitespace-pre-wrap text-sm">{spec?.problem}</p>
            <p className="mt-2 text-sm text-muted-foreground">
              {tr('最终作品', 'Deliverable')}：{spec?.deliverable}
            </p>
            {task.context_changed && (
              <p role="note" className="mt-3 text-sm text-amber-700">
                {tr(
                  '目标或知识范围已变化。作品保留，请重新确认任务标准；旧评审不再作为当前依据。',
                  'The goal or objectives changed. Your work is retained; reconfirm criteria before relying on old reviews.'
                )}
              </p>
            )}
            {!task.contract && (
              <div className="mt-4">
                <p className="mb-3 text-sm">
                  {tr(
                    '这只是建议，尚未替你确认或改变能力记录。',
                    'This is a proposal, not confirmation or evidence of mastery.'
                  )}
                </p>
                <button
                  className={button + ' bg-primary text-primary-foreground'}
                  disabled={busy}
                  onClick={() => void action({ action: 'confirm' })}
                >
                  {tr('接受任务并开始', 'Accept task and begin')}
                </button>
              </div>
            )}
          </header>
          {!!task.contract && (
            <div className="flex flex-col gap-5 lg:flex-row">
              <aside className="w-full shrink-0 lg:w-60">
                <details open className="rounded-2xl border border-border bg-card p-4">
                  <summary className="cursor-pointer font-medium">
                    {tr('里程碑', 'Milestones')}
                  </summary>
                  <ol className="mt-3 space-y-2">
                    {spec?.milestones.map((m, i) => (
                      <li key={m.id}>
                        <button
                          disabled={busy}
                          aria-current={m.id === milestone?.id ? 'step' : undefined}
                          className={
                            'w-full rounded-xl p-3 text-left text-sm ' +
                            (m.id === milestone?.id
                              ? 'bg-primary/10 text-primary'
                              : 'hover:bg-muted')
                          }
                          onClick={() => {
                            if (!protectDraft())
                              void action({ action: 'focus', milestone_id: m.id })
                          }}
                        >
                          <span className="mr-2 text-xs">
                            {task.milestone_states[m.id] === 'done' ? '✓' : i + 1}
                          </span>
                          {m.title}
                        </button>
                      </li>
                    ))}
                  </ol>
                </details>
                <details className="mt-4 rounded-2xl border border-border p-4 text-sm">
                  <summary className="cursor-pointer">
                    {tr('任务标准与版本', 'Task criteria and history')}
                  </summary>
                  {spec?.criteria.map(c => (
                    <p key={c.id} className="mt-3">
                      {c.description}
                      {c.rule && (
                        <span className="block break-all text-xs text-muted-foreground">
                          {c.rule.left}{' '}
                          {c.rule.operator === 'eq' ? '=' : c.rule.operator === 'le' ? '≤' : '≥'}{' '}
                          {c.rule.right}
                        </span>
                      )}
                    </p>
                  ))}
                  {spec?.constraints.map((v, i) => (
                    <p key={i} className="mt-2 text-muted-foreground">
                      {v}
                    </p>
                  ))}
                  <p className="mt-3 text-xs">{spec?.time_budget}</p>
                  <details className="mt-3">
                    <summary>{tr('契约历史', 'Contract history')}</summary>
                    {task.contract_history.map(c => (
                      <p className="mt-2" key={c.version}>
                        v{c.version} · {c.spec.title} · {new Date(c.at * 1000).toLocaleString()}
                      </p>
                    ))}
                  </details>
                </details>
              </aside>
              <main className="min-w-0 flex-1 space-y-4">
                <section className="rounded-2xl bg-primary/5 p-4">
                  <div className="flex flex-wrap justify-between gap-2">
                    <h2 className="font-semibold">{milestone?.title}</h2>
                    <span className="text-xs text-muted-foreground">
                      {tr('阶段完成不代表个人能力达标', 'Milestone completion is not mastery')}
                    </span>
                  </div>
                  <p className="mt-2 text-sm">{milestone?.deliverable}</p>
                  {nextDecision?.reason && (
                    <p className="mt-3 text-sm text-muted-foreground">
                      {tr('津津最近的建议', 'Latest tutor suggestion')}：{nextDecision?.reason}
                    </p>
                  )}
                </section>
                <nav aria-label={tr('任务主视图', 'Task view')} className="flex flex-wrap gap-2">
                  {[
                    ['work', tr('当前作品', 'Current artifact')],
                    ['review', tr('检查与修改', 'Review and revise')],
                    ['ability', tr('个人能力确认', 'Personal ability')],
                  ].map(([id, title]) => (
                    <button
                      key={id}
                      className={button + (tab === id ? ' bg-primary text-primary-foreground' : '')}
                      aria-pressed={tab === id}
                      onClick={() => setTab(id)}
                    >
                      {title}
                    </button>
                  ))}
                </nav>
                {tab === 'work' && (
                  <section className="space-y-4 rounded-2xl border border-border bg-card p-5">
                    <div className="flex flex-wrap justify-between gap-3">
                      <h3 className="font-medium">
                        {historical
                          ? tr('历史作品，只读', 'Historical artifact; read-only')
                          : tr('制作、保存，再检查', 'Create, save, then check')}
                        {artifact ? ' · v' + artifact.version : ''}
                      </h3>
                      <span className="text-xs text-muted-foreground">
                        {dirty
                          ? tr('有未保存修改', 'Unsaved changes')
                          : artifact
                            ? tr('已保存', 'Saved')
                            : tr('尚无作品', 'No artifact yet')}
                      </span>
                    </div>
                    {!!histories.length && (
                      <label className="block text-sm">
                        {tr('作品版本', 'Artifact version')}
                        <select
                          aria-label={tr('选择作品版本', 'Select artifact version')}
                          className={button + ' ml-3 max-w-full bg-background'}
                          value={historical}
                          onChange={e => {
                            if (protectDraft()) return
                            const version = Number(e.target.value)
                            currentVersion.current = version
                            setHistorical(version)
                            void load(task.id, version)
                          }}
                        >
                          <option value={0}>{tr('当前最新版本', 'Latest version')}</option>
                          {histories.map(a => (
                            <option key={a.version} value={a.version}>
                              v{a.version} · {labels[a.contribution]} ·{' '}
                              {new Date(a.at * 1000).toLocaleString()}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {historical ? (
                      <>
                        <MarkdownRenderer content={artifact?.content || ''} />
                        <button
                          className={button}
                          disabled={busy || !active}
                          onClick={() =>
                            void action({
                              action: 'restore',
                              artifact_version: artifact?.version,
                              milestone_id: milestone?.id,
                              parent_version: histories[0]?.version || 0,
                            })
                          }
                        >
                          {tr('把此版本恢复为新版本', 'Restore as a new version')}
                        </button>
                      </>
                    ) : (
                      <>
                        <label className="block text-sm">
                          {tr('作品正文', 'Artifact content')}
                          <textarea
                            aria-label={tr('作品正文', 'Artifact content')}
                            rows={12}
                            maxLength={24000}
                            disabled={!active || busy}
                            value={content}
                            onChange={e => {
                              setContent(e.target.value)
                              markDirty()
                            }}
                            placeholder={milestone?.deliverable}
                            className={input + ' min-h-60 font-mono'}
                          />
                        </label>
                        <details className="rounded-xl bg-muted/30 p-3">
                          <summary className="cursor-pointer text-sm">
                            {tr('数值、引用与贡献来源', 'Values, references and contribution')}
                          </summary>
                          <label className="mt-3 block text-sm">
                            {tr(
                              '结构化数值，每行编号=数值（可选）',
                              'Structured values, one name=value per line (optional)'
                            )}
                            <textarea
                              aria-label={tr('结构化数值', 'Structured values')}
                              rows={3}
                              disabled={!active || busy}
                              value={values}
                              onChange={e => {
                                setValues(e.target.value)
                                markDirty()
                              }}
                              placeholder={'quantity=20\nunit_cost=4.5\nbudget=100'}
                              className={input}
                            />
                          </label>
                          <label className="mt-3 block text-sm">
                            {tr('这份作品如何形成？', 'How was this artifact created?')}
                            <select
                              disabled={!active || busy}
                              value={origin}
                              onChange={e => {
                                setOrigin(e.target.value)
                                markDirty()
                              }}
                              className={input}
                            >
                              {['learner_reported', 'mixed', 'imported', 'unknown'].map(id => (
                                <option key={id} value={id}>
                                  {labels[id]}
                                </option>
                              ))}
                            </select>
                          </label>
                          <p className="mt-2 text-xs text-muted-foreground">
                            {tr(
                              '来源为你的声明，不是独立完成认证。修改AI草稿会保留混合贡献。',
                              'Origin is a declaration, not proof of independence. Editing an AI draft retains mixed contribution.'
                            )}
                          </p>
                          {!!data.sources?.length && (
                            <div className="mt-3 flex flex-wrap gap-3 text-sm">
                              {data.sources.map(s => (
                                <label key={s.id}>
                                  <input
                                    disabled={!active || busy}
                                    type="checkbox"
                                    checked={sources.includes(s.id)}
                                    onChange={e => {
                                      setSources(old =>
                                        e.target.checked
                                          ? [...old, s.id]
                                          : old.filter(v => v !== s.id)
                                      )
                                      markDirty()
                                    }}
                                  />{' '}
                                  {s.label}
                                </label>
                              ))}
                            </div>
                          )}
                          <label className="mt-3 block text-sm">
                            {tr('本次修改说明（可选）', 'Revision note (optional)')}
                            <input
                              maxLength={600}
                              disabled={!active || busy}
                              value={note}
                              onChange={e => {
                                setNote(e.target.value)
                                markDirty()
                              }}
                              className={input}
                            />
                          </label>
                        </details>
                        <div className="flex flex-wrap gap-2">
                          <button
                            className={button + ' bg-primary text-primary-foreground'}
                            disabled={busy || !active || !content.trim()}
                            onClick={() => void save()}
                          >
                            {tr('保存作品版本', 'Save artifact version')}
                          </button>
                          {dirty && (
                            <button className={button} disabled={busy} onClick={() => adopt(data)}>
                              {tr('放弃未保存修改', 'Discard unsaved changes')}
                            </button>
                          )}
                          <button
                            className={button}
                            disabled={
                              busy ||
                              !artifact ||
                              dirty ||
                              !active ||
                              pending ||
                              task.context_changed
                            }
                            onClick={() => {
                              setTab('review')
                              void startJob('review')
                            }}
                          >
                            {tr('检查这份作品', 'Review this artifact')}
                          </button>
                        </div>
                      </>
                    )}
                    {artifact && (
                      <>
                        <p className="text-xs text-muted-foreground">
                          {tr('已保存来源', 'Saved contribution')}：{labels[artifact.contribution]}{' '}
                          · {tr('契约版本', 'Contract version')} {artifact.contract_version}
                        </p>
                        <details>
                          <summary className="cursor-pointer text-sm">
                            {tr('预览与本次差异', 'Preview and changes')}
                          </summary>
                          {!historical && <MarkdownRenderer content={content} />}
                          <pre className="mt-3 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-muted p-3 text-xs">
                            {data.diff ||
                              tr(
                                '这是本阶段第一份作品，或正文未改变。',
                                'First artifact for this milestone, or text unchanged.'
                              )}
                          </pre>
                        </details>
                        <button className={button} onClick={download}>
                          {tr('导出已保存版本', 'Export saved version')}
                        </button>
                      </>
                    )}
                  </section>
                )}
                {tab === 'review' && (
                  <section className="space-y-4 rounded-2xl border border-border bg-card p-5">
                    <h3 className="font-medium">
                      {tr(
                        '作品可用，不等于个人已掌握',
                        'A usable artifact is not proof of mastery'
                      )}
                    </h3>
                    <p className="text-sm text-muted-foreground">
                      {tr(
                        '对照当前任务标准检查已保存版本。旧评审属于旧版本；数值只验证所填数据，开放内容保留不确定性。',
                        'Reviews check saved versions. Old reviews stay with old versions; entered data and open claims retain their limits.'
                      )}
                    </p>
                    <button
                      className={button + ' bg-primary text-primary-foreground'}
                      disabled={
                        busy || !artifact || dirty || !active || pending || task.context_changed
                      }
                      onClick={() => void startJob('review')}
                    >
                      {tr('检查这份作品', 'Review this artifact')}
                    </button>
                    {!artifact && (
                      <p className="text-sm">
                        {tr('先在当前里程碑保存作品。', 'Save an artifact first.')}
                      </p>
                    )}
                    {!task.reviews.length && (
                      <p className="text-sm text-muted-foreground">
                        {tr(
                          '当前版本尚无评审，不沿用其他版本的通过结论。',
                          'No review for this version; other versions do not confer approval.'
                        )}
                      </p>
                    )}
                    {task.reviews.map(r => (
                      <article key={r.id} className="rounded-xl border border-border p-4">
                        <p className="font-medium">
                          v{r.artifact_version} · {labels[r.status] || r.status}
                          {r.stale
                            ? ' · ' + tr('依据已变化，需复核', 'Context changed; review again')
                            : ''}
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">
                          {tr('契约', 'Contract')} v{r.contract_version} ·{' '}
                          {new Date(r.at * 1000).toLocaleString()}
                        </p>
                        {r.results.map(result => (
                          <div
                            key={result.criterion_id}
                            className="mt-4 border-t border-border pt-3"
                          >
                            <h4 className="text-sm font-medium">
                              {result.description} ·{' '}
                              {labels[result.status] || tr('尚不能确认', 'Uncertain')}
                            </h4>
                            <p className="mt-1 text-xs text-muted-foreground">
                              {result.method === 'deterministic'
                                ? tr('程序计算核对', 'Programmatic calculation')
                                : tr('模型建议，非确定性认证', 'Model suggestion, not certified')}
                            </p>
                            <p className="mt-2 whitespace-pre-wrap text-sm">{result.note}</p>
                            {result.quote && (
                              <blockquote className="mt-2 whitespace-pre-wrap border-l-2 border-primary/30 pl-3 text-sm text-muted-foreground">
                                {result.quote}
                              </blockquote>
                            )}
                          </div>
                        ))}
                        <details className="mt-3 text-xs text-muted-foreground">
                          <summary className="cursor-pointer">
                            {tr('评审局限', 'Review limitations')}
                          </summary>
                          {r.limitations.map((v, i) => (
                            <p key={i} className="mt-2">
                              {v}
                            </p>
                          ))}
                        </details>
                      </article>
                    ))}
                  </section>
                )}
                {tab === 'ability' && (
                  <section className="space-y-4 rounded-2xl border border-border bg-card p-5">
                    <h3 className="font-medium">
                      {tr('个人能力看真实表现', 'Personal ability comes from actual performance')}
                    </h3>
                    <p className="text-sm text-muted-foreground">
                      {tr(
                        '作品、里程碑和AI共创不会自动写成掌握或训练标签。这里沿用本项目真实任务和延迟核查记录。',
                        'Artifacts, milestones and AI co-creation do not create mastery or training labels. This view uses actual checks and delayed evidence.'
                      )}
                    </p>
                    {!task.abilities.length && (
                      <p className="text-sm">
                        {tr(
                          '尚未关联知识点，可在契约中补充；不会虚构能力分数。',
                          'No objectives linked yet; add them to the contract without inventing scores.'
                        )}
                      </p>
                    )}
                    {task.abilities.map(a => (
                      <article key={a.id} className="rounded-xl border border-border p-4">
                        <h4 className="font-medium">{a.name}</h4>
                        <p className="mt-2 text-sm">
                          {a.status === 'demonstrated'
                            ? tr(
                                '已有本项目目标下的表现依据',
                                'Evidence exists for the current project goal'
                              )
                            : tr('还需个人独立表现确认', 'Needs independent performance evidence')}
                        </p>
                        {a.model_feedback_used && (
                          <p className="mt-2 text-xs text-muted-foreground">
                            {tr(
                              '部分依据包含模型反馈，保留不确定性。',
                              'Some evidence includes model feedback and uncertainty.'
                            )}
                          </p>
                        )}
                        <p className="mt-2 text-sm">
                          {tr('下一步核查', 'Next check')}：
                          {a.next_check || tr('知识范围待确认', 'Confirm objective scope')}
                        </p>
                        <Link
                          className="mt-3 inline-block text-sm text-primary underline"
                          href={scopedUrl(
                            '/learning/projects/' +
                              encodeURIComponent(pathId) +
                              '/checks?objective=' +
                              encodeURIComponent(a.id)
                          )}
                        >
                          {tr('进入独立核查与复习', 'Open checks and review')}
                        </Link>
                      </article>
                    ))}
                  </section>
                )}
                <section className="rounded-2xl border border-primary/20 bg-primary/5 p-4">
                  <h3 className="text-sm font-medium">
                    {tr('需要时再进入学习活动', 'Open learning activities when needed')}
                  </h3>
                  <div className="mt-3 flex flex-wrap gap-2">
                    {[
                      ['hint', tr('给个方向', 'Give a hint')],
                      ['example', tr('看一个不同例子', 'Different example')],
                      ['tutoring', tr('和津津继续做', 'Continue with tutor')],
                      ['review', tr('让我解释理由', 'Let me explain')],
                      ['classroom', tr('定点补课', 'Targeted lesson')],
                      ['teach_ai', tr('我教AI答辩', 'Teach AI and defend')],
                      ['check', tr('独立核查', 'Independent check')],
                    ].map(([kind, title]) => (
                      <button
                        className={button}
                        key={kind}
                        disabled={busy || !active || !artifact || dirty || !!historical}
                        onClick={() => void activity(kind)}
                      >
                        {title}
                      </button>
                    ))}
                  </div>
                  <p className="mt-3 text-xs text-muted-foreground">
                    {tr(
                      '围绕已保存作品接续；求助不扣分，正式核查另用新任务。',
                      'Continue from saved work. Help carries no penalty; independent checks use fresh tasks.'
                    )}
                  </p>
                </section>
                <div className="flex flex-wrap gap-2">
                  <button
                    className={button}
                    disabled={busy || !active || !artifact || dirty || task.context_changed}
                    onClick={() =>
                      void action({
                        action: 'milestone',
                        milestone_id: milestone?.id,
                        status:
                          task.milestone_states[milestone?.id || ''] === 'done'
                            ? 'in_progress'
                            : 'done',
                      })
                    }
                  >
                    {task.milestone_states[milestone?.id || ''] === 'done'
                      ? tr('返回这一阶段继续修改', 'Reopen milestone')
                      : tr('我已完成这一阶段', 'I finished this milestone')}
                  </button>
                  <details className="text-sm">
                    <summary className={button + ' cursor-pointer'}>
                      {tr('更多任务操作', 'More task actions')}
                    </summary>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <button
                        disabled={busy || dirty || task.state === 'archived'}
                        className={button}
                        onClick={() =>
                          void action({ action: task.state === 'active' ? 'pause' : 'resume' })
                        }
                      >
                        {task.state === 'active'
                          ? tr('暂停任务', 'Pause task')
                          : tr('恢复任务', 'Resume task')}
                      </button>
                      <button
                        disabled={busy || dirty || task.state === 'archived'}
                        className={button}
                        onClick={() => void action({ action: 'finish' })}
                      >
                        {tr(
                          '保存并结束（能力可待确认）',
                          'End task (ability may remain unconfirmed)'
                        )}
                      </button>
                      <button
                        disabled={busy || dirty || task.state === 'archived'}
                        className={button}
                        onClick={() => void action({ action: 'archive' })}
                      >
                        {tr('归档，保留全部版本', 'Archive and retain versions')}
                      </button>
                    </div>
                  </details>
                </div>
              </main>
            </div>
          )}
        </>
      )}
    </LearningShell>
  )
}
