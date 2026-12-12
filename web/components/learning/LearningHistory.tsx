'use client'
import { useCallback, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { projectEndpoint, projectRequest, learningProjectRoute } from '@/lib/learning-project-api'
import { masterySessionRoute as sourceRoute } from '@/lib/learning-routes'
import { masterySessionRoute, MASTERY_OPENING_SCOPE } from '@/lib/mastery-mode'
import { setPendingPrompt } from '@/lib/pending-prompt'
import { inquiryButton as button, inquiryInput as input, newInquiryId } from '@/lib/inquiry-types'

type Evidence = {
  observation_id: string
  question_id: string
  session_id: string
  turn_id: string
  at: number
  result: string
  assistance: string
  grading_method: string
}
type Objective = {
  id: string
  name: string
  independent_n: number
  successes: number
  observed_interval: number[] | null
  assisted_n: number
  semantic_n: number
  goal_achieved: boolean
  evidence: Evidence[]
}
type Snapshot = {
  id?: string
  at?: number
  source_revision?: number
  goal_version: number
  independent_n: number
  assisted_n: number
  semantic_n: number
  process_notes_n: number
  artifact_n: number
  strategy_status: string
  objectives: Objective[]
}
type Experience = {
  id: string
  source_project: string
  source_name: string
  source_objective: string
  source_objective_name: string
  target_objective: string
  state: string
  reason: string
  evidence: Evidence[]
}
type Project = { id: string; name: string; objectives: { id: string; name: string }[] }
type History = {
  source_revision: number
  current: Snapshot
  history: Snapshot[]
  history_total: number
  compacted_snapshots: number
  links: Experience[]
  projects: Project[]
  projects_total: number
  projects_scanned: number
  rules: string[]
}
type SkillSpec = {
  name: string
  template: string
  family: string
  representation: string
  pacing: string
  hypothesis: string
  applicability: string
}
type SkillRevision = {
  version: number
  spec: SkillSpec
  digest: string
  at: number
  actor: string
  session_id: string
  turn_id: string
  observation_ids: string[]
}
type Skill = {
  id: string
  archived: boolean
  revisions: SkillRevision[]
  source_project: string
  source_name: string
  local: boolean
}
type Audit = {
  id: string
  at: number
  goal_version: number
  active_version: string
  candidate_version: string
  reason: string
  status: string
  skill_digest: string
}
type Library = {
  source_revision: number
  skills: Skill[]
  reason: string
  state: {
    consent?: boolean
    status?: string
    active?: { version: string }
    candidate?: { version: string; skill_ref?: { id: string; version: number; project: string } }
  }
  audits: Audit[]
  rules: string[]
  observation_choices: {
    id: string
    objective_id: string
    result: string
    assistance: string
    session_id: string
    turn_id: string
  }[]
}
const empty: SkillSpec = {
  name: '',
  template: 'contrast_first',
  family: 'concept',
  representation: 'plain',
  pacing: 'one_step',
  hypothesis: '',
  applicability: '',
}
const templates = {
  reason_first: '先说明理由',
  contrast_first: '对照不同例子',
  self_explain: '自己解释一步',
  plan_first: '先列计划',
  boundary_check: '辨析适用条件',
}
const families = {
  concept: '概念理解',
  procedure: '流程与步骤',
  strategy: '方法选择',
  metacognition: '自我检查',
  evidence: '证据与依据',
  participation: '表达与参与',
}
const representations = {
  plain: '简明语言',
  visual: '小图示或类比',
  symbolic: '符号联系含义',
  everyday: '日常例子',
}
const pacings = { one_step: '一次一小步', brief_overview: '简短概览后追问' }
const panel = 'rounded-2xl border border-border bg-card p-4 sm:p-5'
const evidenceLink = (project: string, session: string, turn: string) => {
  const url = sourceRoute(project, session)
  return url + (url.includes('?') ? '&' : '?') + 'turn_id=' + encodeURIComponent(turn)
}
const date = (at?: number) => (at ? new Date(at * 1000).toLocaleString('zh-CN') : '当前有效记录')
function SelectField({
  title,
  value,
  options,
  change,
}: {
  title: string
  value: string
  options: Record<string, string>
  change: (v: string) => void
}) {
  return (
    <label className="block text-sm">
      {title}
      <select className={input} value={value} onChange={e => change(e.target.value)}>
        {Object.entries(options).map(([k, v]) => (
          <option key={k} value={k}>
            {v}
          </option>
        ))}
      </select>
    </label>
  )
}
function Sources({ project, rows }: { project: string; rows: Evidence[] }) {
  return (
    <ul className="mt-3 space-y-2 text-sm">
      {rows.map(o => (
        <li className="rounded-xl bg-muted/40 p-3" key={o.observation_id}>
          <p>
            {date(o.at)} ·{' '}
            {o.assistance === 'independent'
              ? '未记录帮助'
              : o.assistance === 'assisted'
                ? '有帮助'
                : '帮助未知'}{' '}
            · {o.grading_method === 'deterministic' ? '程序核对' : '模型反馈'}
          </p>
          <p>
            {o.result === 'correct'
              ? '本次反馈通过'
              : o.result === 'incorrect'
                ? '本次需巩固'
                : '还需核实'}
          </p>
          {o.session_id && (
            <Link
              className="text-primary underline"
              href={evidenceLink(project, o.session_id, o.turn_id)}
            >
              回到来源对话
            </Link>
          )}
          <p className="break-all text-xs text-muted-foreground">观察编号：{o.observation_id}</p>
        </li>
      ))}
    </ul>
  )
}
export default function LearningHistory({ pathId }: { pathId: string }) {
  const router = useRouter()
  const base = projectEndpoint(pathId)
  const [history, setHistory] = useState<History | null>(null),
    [library, setLibrary] = useState<Library | null>(null)
  const [tab, setTab] = useState('timeline'),
    [error, setError] = useState(''),
    [notice, setNotice] = useState(''),
    [busy, setBusy] = useState(false)
  const [source, setSource] = useState(''),
    [sourceObjective, setSourceObjective] = useState(''),
    [target, setTarget] = useState(''),
    [reason, setReason] = useState('')
  const [editing, setEditing] = useState(false),
    [draft, setDraft] = useState<SkillSpec>({ ...empty }),
    [editingId, setEditingId] = useState(''),
    [editingVersion, setEditingVersion] = useState(0),
    [observations, setObservations] = useState<string[]>([])
  const [chosenSkill, setChosenSkill] = useState(''),
    [chosenVersion, setChosenVersion] = useState(0)
  const generation = useRef(0)
  const load = useCallback(async () => {
    const run = ++generation.current
    try {
      const [h, l] = await Promise.all([
        projectRequest<History>(base + '/learning-history'),
        projectRequest<Library>(base + '/strategy-library'),
      ])
      if (generation.current !== run) return
      setHistory(h)
      setLibrary(l)
      setError('')
    } catch (e) {
      if (generation.current === run) setError(e instanceof Error ? e.message : '读取失败')
    }
  }, [base])
  useEffect(() => {
    void load()
    return () => {
      generation.current++
    }
  }, [load])
  async function act(
    endpoint: 'learning-history' | 'strategy-library',
    payload: Record<string, unknown>,
    done?: () => void
  ) {
    const run = ++generation.current
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const revision =
        endpoint === 'learning-history' ? history?.source_revision : library?.source_revision
      await projectRequest(base + '/' + endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...payload,
          source_revision: revision,
          request_id: newInquiryId('history'),
        }),
      })
      if (generation.current !== run) return
      done?.()
      setNotice('已保存，可追溯原记录；未新增个人掌握或训练标签。')
      await load()
    } catch (e) {
      if (generation.current === run)
        setError(e instanceof Error ? e.message : '操作失败；输入已保留')
    } finally {
      setBusy(false)
    }
  }
  function discuss() {
    setPendingPrompt(
      '请读取当前项目的学习交接与 mastery_strategy_library。结合真实观察，说明下一步怎样学；如已同意试用，判断保持原方式或设计有依据的有界教学技能。证据不足时明确保持，不伪造观察、不从旧项目转移掌握。需要改变目标时先与我讨论。',
      MASTERY_OPENING_SCOPE
    )
    router.push(masterySessionRoute(pathId, 'study'))
  }
  const sourceProject = history?.projects.find(p => p.id === source)
  const skill = library?.skills.find(s => s.source_project + ':' + s.id === chosenSkill)
  const revision = skill?.revisions.find(
    r => r.version === (chosenVersion || skill.revisions.length)
  )
  const edit = (s: Skill, r: SkillRevision) => {
    setDraft({ ...r.spec })
    setEditingId(s.id)
    setEditingVersion(r.version)
    setEditing(true)
    setObservations(
      r.observation_ids.filter(id => library?.observation_choices.some(o => o.id === id))
    )
  }
  return (
    <section className="space-y-4" aria-label="长期经历与个人策略库">
      <div className={panel}>
        <h2 className="text-lg font-semibold">看到变化，再决定下一步</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          记录来自哪里、适用于什么范围，比一个总分更重要。历史经历可参考，当前能力仍需新的表现。
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          {[
            ['timeline', '变化轨迹'],
            ['references', '经历参考'],
            ['skills', '个人策略库'],
          ].map(([key, title]) => (
            <button
              className={button + (tab === key ? ' bg-primary text-primary-foreground' : '')}
              aria-pressed={tab === key}
              onClick={() => setTab(key)}
              key={key}
            >
              {title}
            </button>
          ))}
          <button disabled={busy} className={button} onClick={() => void load()}>
            刷新记录
          </button>
        </div>
      </div>
      {error && (
        <p
          role="alert"
          className="rounded-xl border border-destructive/40 p-3 text-sm text-destructive"
        >
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="rounded-xl bg-primary/5 p-3 text-sm">
          {notice}
        </p>
      )}
      {!history && !error && <p role="status">正在核对来源与版本…</p>}
      {tab === 'timeline' && history && (
        <>
          <div className={panel}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h3 className="font-semibold">
                当前目标版本 {history.current.goal_version} · 本项目
              </h3>
              <button
                disabled={busy}
                className={button}
                onClick={() => void act('learning-history', { action: 'snapshot' })}
              >
                保存当前学习快照
              </button>
            </div>
            <dl className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
              {[
                ['程序核对的无辅助作答', history.current.independent_n],
                ['有帮助的表现', history.current.assisted_n],
                ['模型反馈', history.current.semantic_n],
                ['作品版本', history.current.artifact_n],
              ].map(([title, n]) => (
                <div key={title}>
                  <dt className="text-sm text-muted-foreground">{title}</dt>
                  <dd className="mt-1 text-2xl font-semibold">{n}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-3 text-sm">
              {history.current.independent_n
                ? '以下描述已经观察到的表现，不是固定能力评分。'
                : '尚无程序核对的无辅助表现，起点保持待确认。可以先学习，不要求先答题。'}
            </p>
          </div>
          {history.current.objectives.map(o => (
            <details className={panel} key={o.id}>
              <summary className="cursor-pointer font-medium">
                {o.name} · {o.goal_achieved ? '当前目标已有支持依据' : '能力仍需确认'}
              </summary>
              <p className="mt-3 text-sm">
                程序核对的无辅助表现：{o.successes}/{o.independent_n}；受助表现 {o.assisted_n}{' '}
                次；模型反馈 {o.semantic_n} 次。
              </p>
              {o.observed_interval && (
                <p className="mt-2 text-sm text-muted-foreground">
                  已观察答题比例的区间：{Math.round(o.observed_interval[0] * 100)}%–
                  {Math.round(o.observed_interval[1] * 100)}
                  %。受任务和样本限制，不是你的真实能力概率。
                </p>
              )}
              <Sources project={pathId} rows={o.evidence} />
            </details>
          ))}
          <div className={panel}>
            <h3 className="font-semibold">变化轨迹</h3>
            <p className="mt-2 text-sm text-muted-foreground">
              不同目标版本分别看；旧记录可能包含后来失效的依据，当前结果以顶部为准。自动保存有实质变化的学习状态，读取和聊天流量不会凑快照。
            </p>
            {!history.history.length && (
              <p className="mt-4">
                还没有历史快照；可保存一次当前状态，也会在后续学习变化时自动记录。
              </p>
            )}
            <ol className="mt-4 space-y-3">
              {[...history.history].reverse().map(s => (
                <li className="border-l-2 border-primary/30 pl-4" key={s.id}>
                  <p className="font-medium">
                    {date(s.at)} · 目标 v{s.goal_version}
                  </p>
                  <p className="text-sm text-muted-foreground">
                    无辅助程序核对 {s.independent_n} · 有帮助 {s.assisted_n} · 模型反馈{' '}
                    {s.semantic_n} · 作品 {s.artifact_n}
                  </p>
                  <p className="text-xs text-muted-foreground">项目记录版本 {s.source_revision}</p>
                </li>
              ))}
            </ol>
            {history.history_total > history.history.length && (
              <p className="mt-3 text-sm">
                展示最近 {history.history.length}/{history.history_total} 份快照。
              </p>
            )}
            {!!history.compacted_snapshots && (
              <p className="mt-3 text-sm">
                已压缩 {history.compacted_snapshots} 份较早摘要；原始学习证据和事件保留。
              </p>
            )}
          </div>
          <details className={panel}>
            <summary>怎么看这些记录</summary>
            <ul className="mt-3 space-y-2 text-sm">
              {history.rules.map(x => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </details>
        </>
      )}
      {tab === 'references' && history && (
        <>
          <div className={panel}>
            <h3 className="font-semibold">选择一段与当前学习有关的经历</h3>
            <p className="mt-2 text-sm text-muted-foreground">
              仅当前本人工作区。你确认“为什么有关”，不因名称相似而自动合并知识点；可随时移除参考。
            </p>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label className="text-sm">
                原项目
                <select
                  className={input}
                  value={source}
                  onChange={e => {
                    setSource(e.target.value)
                    setSourceObjective('')
                  }}
                >
                  <option value="">请选择</option>
                  {history.projects.map(p => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-sm">
                原知识范围
                <select
                  className={input}
                  value={sourceObjective}
                  onChange={e => setSourceObjective(e.target.value)}
                >
                  <option value="">请选择</option>
                  {sourceProject?.objectives.map(o => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-sm">
                当前知识范围
                <select className={input} value={target} onChange={e => setTarget(e.target.value)}>
                  <option value="">请选择</option>
                  {history.current.objectives.map(o => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-sm">
                这段经历有什么可借鉴的地方
                <input
                  className={input}
                  value={reason}
                  maxLength={600}
                  onChange={e => setReason(e.target.value)}
                />
              </label>
            </div>
            <button
              disabled={busy || !source || !sourceObjective || !target || !reason.trim()}
              className={button + ' mt-4'}
              onClick={() =>
                void act(
                  'learning-history',
                  {
                    action: 'link',
                    source_project: source,
                    source_objective: sourceObjective,
                    target_objective: target,
                    reason,
                  },
                  () => setReason('')
                )
              }
            >
              关联为方法参考
            </button>
            <p className="mt-2 text-xs text-muted-foreground">
              已扫描 {history.projects_scanned}/{history.projects_total}{' '}
              个项目；每次最多显示200个项目。
            </p>
          </div>
          {!history.links.length && (
            <p className={panel}>尚未关联旧经历，完全可以直接开始当前学习。</p>
          )}
          {history.links.map(link => (
            <article className={panel} key={link.id}>
              <div className="flex flex-wrap justify-between gap-2">
                <h3 className="font-semibold">
                  {link.source_name} · {link.source_objective_name}
                </h3>
                <span className="text-sm">
                  {link.state === 'current'
                    ? '来源范围仍有效'
                    : link.state === 'needs_review'
                      ? '来源或目标已变，请重新确认'
                      : '来源不可用'}
                </span>
              </div>
              <p className="mt-2 text-sm">我的关联理由：{link.reason}</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <Link className={button} href={learningProjectRoute(link.source_project)}>
                  查看原项目
                </Link>
                {link.state === 'needs_review' && (
                  <button
                    disabled={busy}
                    className={button}
                    onClick={() =>
                      void act('learning-history', {
                        action: 'refresh_link',
                        link_id: link.id,
                        source_project: link.source_project,
                        source_objective: link.source_objective,
                        target_objective: link.target_objective,
                        reason: link.reason,
                      })
                    }
                  >
                    按当前来源重新确认
                  </button>
                )}
                <button
                  disabled={busy}
                  className={button}
                  onClick={() =>
                    void act('learning-history', { action: 'unlink', link_id: link.id })
                  }
                >
                  移除参考
                </button>
              </div>
              <Sources project={link.source_project} rows={link.evidence} />
              <p className="mt-3 text-xs text-muted-foreground">
                只供方法讨论，不计入当前项目掌握或训练。
              </p>
            </article>
          ))}
        </>
      )}
      {tab === 'skills' && library && (
        <>
          <div className={panel}>
            <h3 className="font-semibold">当前策略决定</h3>
            <p className="mt-3">{library.reason}</p>
            <p className="mt-2 text-sm text-muted-foreground">
              {library.state.consent
                ? '已开启本人项目试用'
                : '尚未开启试用；可在“教学方式试用”中决定'}{' '}
              · 生效版本 {library.state.active?.version || 'baseline'}
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <button disabled={busy} className={button} onClick={discuss}>
                与津津讨论改进
              </button>
              <button
                disabled={busy}
                className={button}
                onClick={() => void act('strategy-library', { action: 'evaluate' })}
              >
                重新审查当前证据
              </button>
              <button
                disabled={busy}
                className={button}
                onClick={() => {
                  setDraft({ ...empty })
                  setEditingId('')
                  setEditingVersion(0)
                  setEditing(true)
                  setObservations([])
                }}
              >
                新建技能草稿
              </button>
            </div>
          </div>
          {editing && (
            <form
              className={panel}
              onSubmit={e => {
                e.preventDefault()
                void act(
                  'strategy-library',
                  {
                    action: 'save',
                    skill_id: editingId,
                    skill_version: editingVersion,
                    spec: draft,
                    observation_ids: observations,
                  },
                  () => setEditing(false)
                )
              }}
            >
              <h3 className="font-semibold">
                {editingId ? '保存新的技能版本' : '设计一个可检验的教学方法'}
              </h3>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                <label className="text-sm">
                  技能名称
                  <input
                    required
                    className={input}
                    maxLength={80}
                    value={draft.name}
                    onChange={e => setDraft({ ...draft, name: e.target.value })}
                  />
                </label>
                <SelectField
                  title="教学动作"
                  value={draft.template}
                  options={templates}
                  change={v => setDraft({ ...draft, template: v })}
                />
                <SelectField
                  title="支持类型"
                  value={draft.family}
                  options={families}
                  change={v => setDraft({ ...draft, family: v })}
                />
                <SelectField
                  title="呈现方式"
                  value={draft.representation}
                  options={representations}
                  change={v => setDraft({ ...draft, representation: v })}
                />
                <SelectField
                  title="节奏"
                  value={draft.pacing}
                  options={pacings}
                  change={v => setDraft({ ...draft, pacing: v })}
                />
                <label className="text-sm">
                  适用情境
                  <input
                    required
                    minLength={4}
                    maxLength={400}
                    className={input}
                    value={draft.applicability}
                    onChange={e => setDraft({ ...draft, applicability: e.target.value })}
                  />
                </label>
                <label className="text-sm sm:col-span-2">
                  可检验的改进假设
                  <textarea
                    required
                    minLength={8}
                    maxLength={600}
                    className={input}
                    value={draft.hypothesis}
                    onChange={e => setDraft({ ...draft, hypothesis: e.target.value })}
                  />
                </label>
              </div>
              <p className="mt-3 text-sm text-muted-foreground">
                保存草稿不会开始试用，不允许编辑评分、权限、目标或模型权重。修改已有技能产生新版本。
              </p>
              <div className="mt-4 flex gap-2">
                <button disabled={busy} className={button + ' bg-primary text-primary-foreground'}>
                  保存技能版本
                </button>
                <button
                  type="button"
                  disabled={busy}
                  className={button}
                  onClick={() => setEditing(false)}
                >
                  取消
                </button>
              </div>
            </form>
          )}
          <div className={panel}>
            <h3 className="font-semibold">选择确切技能版本</h3>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <label className="text-sm">
                技能
                <select
                  className={input}
                  value={chosenSkill}
                  onChange={e => {
                    setChosenSkill(e.target.value)
                    setChosenVersion(0)
                    setObservations([])
                  }}
                >
                  <option value="">请选择</option>
                  {library.skills.map(s => (
                    <option
                      key={s.source_project + ':' + s.id}
                      value={s.source_project + ':' + s.id}
                    >
                      {s.revisions.at(-1)?.spec.name} · {s.local ? '本项目' : s.source_name}
                      {s.archived ? '（已归档）' : ''}
                    </option>
                  ))}
                </select>
              </label>
              {skill && (
                <label className="text-sm">
                  版本
                  <select
                    className={input}
                    value={chosenVersion || skill.revisions.length}
                    onChange={e => setChosenVersion(Number(e.target.value))}
                  >
                    {skill.revisions.map(r => (
                      <option key={r.version} value={r.version}>
                        v{r.version} · {date(r.at)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
            {skill && revision && (
              <div className="mt-4 space-y-3">
                <h4 className="font-semibold">
                  {revision.spec.name} · v{revision.version}
                </h4>
                <p className="text-sm">
                  {templates[revision.spec.template as keyof typeof templates]} /{' '}
                  {representations[revision.spec.representation as keyof typeof representations]} /{' '}
                  {pacings[revision.spec.pacing as keyof typeof pacings]}
                </p>
                <p className="text-sm">适用：{revision.spec.applicability}</p>
                <p className="text-sm">假设：{revision.spec.hypothesis}</p>
                <p className="break-all text-xs text-muted-foreground">
                  版本指纹 {revision.digest}
                </p>
                <p className="text-sm">
                  来源：{revision.actor === 'learner' ? '本人设计（自述）' : '津津依据观察提出'} ·
                  不能据此声称已证实有效。
                </p>
                {revision.session_id && (
                  <Link
                    className="text-sm text-primary underline"
                    href={evidenceLink(skill.source_project, revision.session_id, revision.turn_id)}
                  >
                    查看技能设计对话
                  </Link>
                )}
                <div className="flex flex-wrap gap-2">
                  {skill.local && !skill.archived && (
                    <>
                      <button
                        disabled={busy || revision.version !== skill.revisions.length}
                        className={button}
                        onClick={() => edit(skill, revision)}
                      >
                        修改为新版本
                      </button>
                      <button
                        disabled={busy}
                        className={button}
                        onClick={() =>
                          void act('strategy-library', { action: 'archive', skill_id: skill.id })
                        }
                      >
                        归档技能
                      </button>
                    </>
                  )}
                  <button
                    disabled={busy || skill.archived || !library.state.consent}
                    className={button}
                    onClick={() =>
                      void act('strategy-library', {
                        action: 'try',
                        source_project: skill.source_project,
                        skill_id: skill.id,
                        skill_version: revision.version,
                        observation_ids: observations,
                      })
                    }
                  >
                    以此版本开始本项目试用
                  </button>
                </div>
              </div>
            )}
            <details className="mt-4 rounded-xl bg-muted/30 p-3">
              <summary className="cursor-pointer text-sm">
                选择作为设计或试用依据的当前观察（已选 {observations.length}）
              </summary>
              <p className="my-3 text-sm text-muted-foreground">
                正式试用需至少6条有效表现，最多引用10条；数据不足时保持原方式，不要求刷题或故意答错。
              </p>
              {!library.observation_choices.length && (
                <p className="text-sm">当前暂无可引用观察；技能可先存草稿，继续自然学习。</p>
              )}
              {library.observation_choices.map(o => (
                <label className="mt-2 flex items-start gap-2 text-sm" key={o.id}>
                  <input
                    type="checkbox"
                    checked={observations.includes(o.id)}
                    disabled={!observations.includes(o.id) && observations.length >= 10}
                    onChange={e =>
                      setObservations(old =>
                        e.target.checked ? [...old, o.id] : old.filter(id => id !== o.id)
                      )
                    }
                  />
                  <span className="break-all">
                    {o.id} · {o.result === 'correct' ? '本次通过' : '待巩固或核实'} ·{' '}
                    {o.assistance === 'independent' ? '未记录帮助' : '有帮助或未知'}
                  </span>
                </label>
              ))}
            </details>
          </div>
          <div className={panel}>
            <h3 className="font-semibold">策略审查记录</h3>
            {!library.audits.length && (
              <p className="mt-3 text-sm">
                还没有审查记录。开启试用后，新的有效表现会触发检查；也可手动重新审查。
              </p>
            )}
            <ol className="mt-3 space-y-3">
              {[...library.audits].reverse().map(a => (
                <li className="rounded-xl bg-muted/30 p-3 text-sm" key={a.id}>
                  <p className="font-medium">
                    {date(a.at)} · 目标 v{a.goal_version}
                  </p>
                  <p className="mt-2">{a.reason}</p>
                  <p className="mt-2 break-all text-xs text-muted-foreground">
                    生效 {a.active_version} · 候选 {a.candidate_version || '无'}
                  </p>
                </li>
              ))}
            </ol>
          </div>
          <details className={panel}>
            <summary>策略库的范围与限制</summary>
            <ul className="mt-3 space-y-2 text-sm">
              {library.rules.map(x => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </details>
        </>
      )}
    </section>
  )
}
