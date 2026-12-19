'use client'
import { ExamQuestion } from './ExamQuestion'
import { decisionLabel } from './DiagnosticAgent'
import { projectEndpoint } from '@/lib/learning-project-api'
import { useState, useEffect, useRef } from 'react'
import { projectRequest } from '@/lib/learning-project-api'
import MarkdownRenderer from '@/components/common/MarkdownRenderer'

type History = {
  papers?: {
    date: string
    ref: string
    points: number
    rate: number
    items: {
      number: string
      text: string
      ref: string
      points: number
      maximum: number
      answer: string | null
    }[]
  }[]
  count: number
  exams: number
  days: { date: string; points: [number, string][]; ref: string; delta: number }[]
}
type Item = {
  pid: number
  text: string
  difficulty: number
  reason: string
  source: string
  name: string
}
type Surface = 'tutor' | 'teach_ai' | 'classroom' | 'diagnosis'
const labels = {
  tutor: '津津陪学',
  teach_ai: '我教 AI',
  classroom: '互动课堂',
  diagnosis: '学习诊断',
}
type Selection = {
  rationale?: string
  mode: 'agent' | 'local'
  request: string | null
  label: string
  help: string
  low: number
  high: number
  remaining: number
  count: number
  evaluated: number
  recalled: number
  forecast: number | null
  prediction_status: 'ok' | 'cold' | 'unavailable'
  historical: number | null
  recent: number
  bkt: number | null
  effects: Record<string, { n: number; correct: number; brier: number | null }>
}
type Receipt = {
  selection?: Selection
  surface?: Surface
  planning?: { action: string; reason: string; status?: string }

  answer: string
  key: string
  bkt: number
  akt: number | null
  primary: string
  recommendation: Item
  solution?: string
  date: string
  next_akt?: number
  next_pid?: number
}
type Report = {
  selection?: Selection
  personal_ready?: boolean
  agent_enabled?: boolean
  pending: boolean
  guidance: {
    objective?: string
    name?: string
    support?: string
    suggestion?: string
    bank_count: number
    native_count: number
    teach_count: number
    review: { id: string; name: string; reason: string }[]
  }

  available: boolean
  history: History
  matched: {
    name: string
    date: string | null
    value: number | null
    reason: string
    source: string
    recent: number
  }[]
  questions: Item[]
  logs: Receipt[]
  model: string
  rule: string
}
const btn = 'rounded-lg border border-border px-3 py-2 text-sm hover:bg-muted disabled:opacity-50'
const card = 'rounded-2xl border border-border bg-card p-5 space-y-3'
const muted = 'text-sm text-muted-foreground'
function pct(x?: number | null) {
  return x == null ? '暂无预测' : (100 * x).toFixed(1) + '%'
}

type PaperItem = NonNullable<History['papers']>[number]['items'][number]

// A shared score block in the imported papers may have several distinct stems.
// Do not sum those scores or infer separate marks for the individual parts.
function PaperItems({ items }: { items: PaperItem[] }) {
  const groups = new Map<string, PaperItem[]>()
  for (const item of items) {
    const group = groups.get(item.number)
    if (group) group.push(item)
    else groups.set(item.number, [item])
  }
  return Array.from(groups, ([number, parts]) => {
    const first = parts[0]
    const shared =
      parts.length > 1 &&
      parts.every(part => part.points === first.points && part.maximum === first.maximum)
    return (
      <details className="mt-2 pl-3 text-sm" key={number}>
        <summary className="cursor-pointer">
          第 {number} 题{shared ? `（共 ${parts.length} 小题）· 合计 ` : ' · '}
          {shared || parts.length === 1 ? `${first.points} / ${first.maximum} 分` : '分项计分'}
        </summary>
        {parts.map((part, index) => (
          <div key={part.ref} className="mt-3">
            {parts.length > 1 && (
              <p className="font-medium">
                第 {index + 1} 小题{!shared && ` · ${part.points} / ${part.maximum} 分`}
              </p>
            )}
            <ExamQuestion text={part.text} />
            <p className={muted}>
              作答 #{part.ref} · {part.answer || '原卷未记录答案'}
            </p>
          </div>
        ))}
      </details>
    )
  })
}

function Archive({ h, expanded = false }: { h: History; expanded?: boolean }) {
  if (!h.days.length && !h.papers?.length) return null
  return (
    <details className={card} open={expanded}>
      <summary className="cursor-pointer font-medium">
        历史数学诊断 · {h.exams} 次考试 · {h.count} 条逐题记录
      </summary>
      <p className={muted}>仅供复查选题。未测量的知识点不计为薄弱，历史分数不代表现在的能力。</p>
      {h.papers?.length ? (
        <details>
          <summary className="cursor-pointer">查看历次考试和原始作答</summary>
          {h.papers.map(p => (
            <details className="mt-3" key={p.ref}>
              <summary className="cursor-pointer">
                {p.date} · 试卷记录 #{p.ref} · 得分 {p.points}
              </summary>
              <PaperItems items={p.items} />
            </details>
          ))}
        </details>
      ) : null}
      {h.days.map(day => (
        <details key={day.ref} className="border-t border-border pt-3">
          <summary className="cursor-pointer">
            {day.date} · 测过 {day.points.length} / 434 个知识点
          </summary>
          <p className={muted}>
            历史快照 #{day.ref} · CPU 重放最大差值 {day.delta?.toFixed(4)}
          </p>
          {day.points.map(([v, n]) => (
            <div className="flex items-center gap-3 py-1 text-sm" key={n}>
              <span className="flex-1">{n}</span>
              <progress className="w-1/4 accent-primary" value={v} max={1} />
              {pct(v)}
            </div>
          ))}
        </details>
      ))}
    </details>
  )
}

export function HistoryStart({ choose }: { choose?: (n: string) => void }) {
  const [history, set] = useState<History | null>()
  const [failed, setFailed] = useState(false)
  const [attempt, retry] = useState(0)
  useEffect(() => {
    let live = true
    projectRequest<History & { available: boolean }>('/math-history', { cache: 'no-store' })
      .then(x => {
        if (live) set(x.available ? x : null)
      })
      .catch(() => {
        if (live) setFailed(true)
      })
    return () => {
      live = false
    }
  }, [attempt])
  if (failed)
    return (
      <p className="mt-6 text-sm" role="alert">
        历史数学诊断暂时无法加载。
        <button
          type="button"
          className="underline"
          onClick={() => {
            setFailed(false)
            retry(n => n + 1)
          }}
        >
          重试
        </button>
      </p>
    )
  if (!history || (!history.days.length && !history.papers?.length)) {
    if (choose) return null
    return (
      <p className="mt-6 text-sm text-muted-foreground" role="status">
        {history === undefined ? '正在读取历史数学诊断…' : '当前账号暂无历史数学诊断记录。'}
      </p>
    )
  }
  return (
    <section className="mt-6 space-y-3">
      <Archive h={history} expanded={!choose} />
      {choose && history.days[0]?.points.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className={muted}>按最近一次历史记录选个复查主题</span>
          {history.days[0].points.slice(0, 3).map(([, name]) => (
            <button
              className={btn}
              key={name}
              onClick={() => {
                choose(name)
                document.getElementById('project-goal')?.focus()
              }}
            >
              {name}
            </button>
          ))}
        </div>
      )}
    </section>
  )
}

function SelectionDetails({ plan }: { plan: Selection }) {
  const names: Record<string, string> = {
    verify: '核查起点',
    consolidate: '巩固基础',
    practice: '循序练习',
    transfer: '迁移挑战',
  }
  return (
    <details className="rounded-xl bg-muted/50 px-3 py-2 text-sm">
      <summary className="cursor-pointer font-medium">
        {plan.mode === 'agent' ? '智能体选题' : '本地选题'} · {plan.label}
        {plan.mode === 'agent' && ` · 第 ${plan.count - plan.remaining + 1}/${plan.count} 题`}
        <span className="ml-2 text-muted-foreground">选题依据</span>
      </summary>
      <div className="mt-2 space-y-1 leading-6 text-muted-foreground">
        {plan.rationale && <p>{plan.rationale}</p>}
        <p>
          目标知识点已练 {plan.recent} 次 · 历史预测 {pct(plan.historical)} · 作答前 BKT 估计{' '}
          {pct(plan.bkt)}
        </p>
        <p>
          候选 {plan.recalled} 题 · 期望答对概率 {plan.low}%～{plan.high}%
        </p>
        {plan.prediction_status === 'ok' ? (
          <p>
            AKT 已预测 {plan.evaluated} 题，本题预测 {pct(plan.forecast)}
            。预测仅供选题参考，题目有限时会兼顾难度与覆盖范围。
          </p>
        ) : (
          <p>
            {plan.prediction_status === 'cold'
              ? '还没有作答序列，先用基础题了解起点。'
              : 'AKT 暂不可用，已按知识点和难度选题。'}
          </p>
        )}
        {Object.keys(plan.effects).length > 0 && (
          <div>
            <p>同一主知识点最近最多 12 次练习，仅作观察</p>
            {Object.entries(plan.effects).map(([intent, row]) => (
              <p key={intent}>
                {names[intent]} · 答对 {row.correct}/{row.n}
                {row.brier != null && ' · 预测均方误差 ' + row.brier.toFixed(3)}
              </p>
            ))}
          </div>
        )}
      </div>
    </details>
  )
}

function Result({ r }: { r: Receipt }) {
  return (
    <div className="space-y-2 text-sm">
      <b>
        {r.answer === r.key ? '回答正确' : '再想一想'} · 你的选择 {r.answer} · 题库答案 {r.key}
      </b>
      {r.selection && <SelectionDetails plan={r.selection} />}
      {r.solution && <MarkdownRenderer content={r.solution} />}
      <p className={muted}>
        {r.primary} · AKT 作答前预测 {pct(r.akt)} · 作答后 BKT 估计 {pct(r.bkt)}
      </p>
    </div>
  )
}

export function PracticeEntry({
  pathId,
  objective,
  surface,
}: {
  pathId: string
  objective: string
  surface: Surface
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        type="button"
        className="rounded-lg px-2 py-1 text-xs font-medium text-primary hover:bg-muted"
        onClick={() => {
          setOpen(true)
          dialog.current?.showModal()
        }}
      >
        推荐练习
      </button>
      <dialog
        ref={dialog}
        onClose={() => setOpen(false)}
        aria-label="当前知识点推荐练习"
        className="m-auto max-h-[85dvh] w-[min(95vw,44rem)] overflow-y-auto rounded-2xl border border-border bg-background text-foreground backdrop:bg-black/40"
      >
        <div className="sticky top-0 z-10 flex items-center justify-between bg-background px-5 py-3">
          <b>{labels[surface]} · 推荐练习</b>
          <button className={btn} type="button" onClick={() => dialog.current?.close()}>
            关闭
          </button>
        </div>
        {open && (
          <div className="px-5 pb-5">
            <MathPractice
              key={pathId + objective}
              endpoint={projectEndpoint(pathId) + '/diagnosis'}
              objective={objective}
              surface={surface}
            />
          </div>
        )}
      </dialog>
    </>
  )
}

export default function MathPractice({
  endpoint,
  objective = '',
  surface = 'diagnosis',
  preferenceRevision,
  onUpdated,
}: {
  endpoint: string
  objective?: string
  surface?: Surface
  preferenceRevision?: number
  onUpdated?: () => void
}) {
  const [auto, setAuto] = useState(true)
  const [planning, setPlanning] = useState(false)
  const [notice, notify] = useState('')
  const [focus, setFocus] = useState(objective)
  const filter = '&objective=' + encodeURIComponent(focus) + '&surface=' + surface

  const [grade, setGrade] = useState('七年级')
  const [data, set] = useState<Report>()
  const [result, show] = useState<Receipt>()
  const [busy, wait] = useState(false)
  const [err, error] = useState('')
  const [rev, reload] = useState(0)
  useEffect(() => {
    let live = true
    set(undefined)
    error('')
    projectRequest<Report>(endpoint + '/math?grade=' + encodeURIComponent(grade) + filter, {
      cache: 'no-store',
    })
      .then(x => {
        if (live) set(x)
      })
      .catch(e => {
        if (live) error(e.message)
      })
    return () => {
      live = false
    }
  }, [endpoint, grade, rev, filter, preferenceRevision])
  async function startRound() {
    wait(true)
    setPlanning(true)
    notify('')
    error('')
    try {
      const reply = await projectRequest<{ status: string }>(endpoint + '/math/round', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ grade, objective: focus, surface }),
      })
      if (reply.status !== 'applied') notify(decisionLabel(reply.status) || '本轮使用本地选题。')
      onUpdated?.()
      reload(x => x + 1)
    } catch (e) {
      error(e instanceof Error ? e.message : '智能选题暂不可用，可继续本地练习。')
    } finally {
      setPlanning(false)
      wait(false)
    }
  }
  async function submit(pid: number, answer: string) {
    notify('')
    wait(true)
    error('')
    try {
      show(
        await projectRequest<Receipt>(endpoint + '/math', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            grade,
            pid,
            answer,
            objective: focus,
            surface,
            auto_plan: auto,
            round_id: data?.selection?.request || 'local',
          }),
        })
      )
      onUpdated?.()
      reload(x => x + 1)
    } catch (e) {
      error(e instanceof Error ? e.message : '提交失败')
    } finally {
      wait(false)
    }
  }
  const g = data?.guidance
  async function support(action: string) {
    wait(true)
    try {
      await projectRequest(endpoint.replace(/\/diagnosis$/, '') + '/learning-support/choice', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ objective_id: g?.objective, action }),
      })
      onUpdated?.()
      reload(x => x + 1)
    } catch (e) {
      error(e instanceof Error ? e.message : '未能保存')
    } finally {
      wait(false)
    }
  }
  const q = data?.questions[0]
  const last = data?.logs[0]
  return (
    <section className="space-y-4">
      {err && (
        <p role="alert">
          {err}{' '}
          <button className={btn} onClick={() => reload(x => x + 1)}>
            重新加载
          </button>
        </p>
      )}
      {result && (
        <div aria-live="polite" className={card}>
          <MarkdownRenderer content={result.recommendation.text} />
          <Result r={result} />
          {result.planning && (
            <p className={muted}>
              {result.planning.action === 'reorder'
                ? '已调整后续顺序，可在「计划变化」撤销。'
                : '计划未调整。'}
              {result.planning.reason}
              {result.planning.status && (
                <span className="mt-1 block text-xs">{decisionLabel(result.planning.status)}</span>
              )}
            </p>
          )}
          <button type="button" className={btn} onClick={() => show(undefined)}>
            查看下一题
          </button>
        </div>
      )}
      {!data ? (
        !err && <p>正在匹配题库…</p>
      ) : !data.available ? (
        <p>尚未接入数学题库，仍可使用项目练习。</p>
      ) : (
        <>
          {g?.objective && (
            <div className={card}>
              <b>{g.name}</b>
              <p>{g.suggestion}</p>
              <p className={muted}>
                项目有效作答 {g.native_count} · 题库复查 {g.bank_count} · 我教 AI 报告{' '}
                {g.teach_count}
              </p>
              <details>
                <summary className="cursor-pointer text-sm">{g.support} · 调整帮助</summary>
                <div className="mt-2 flex flex-wrap gap-2">
                  {[
                    ['restore_support', '恢复帮助'],
                    ['adaptive', '按需帮助'],
                    ['independent', '先独立试试'],
                  ].map(([v, label]) => (
                    <button
                      type="button"
                      key={v}
                      disabled={busy}
                      className={btn}
                      onClick={() => void support(v)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </details>
            </div>
          )}
          {!objective && !!g?.review.length && !result && (
            <div className="flex flex-wrap gap-2">
              {g.review.map(x => (
                <button
                  type="button"
                  key={x.id}
                  className={btn}
                  disabled={busy}
                  onClick={() => {
                    notify('')
                    setFocus(x.id)
                  }}
                >
                  {x.name} · {x.reason}
                </button>
              ))}
              {focus && (
                <button
                  type="button"
                  className={btn}
                  onClick={() => {
                    notify('')
                    setFocus('')
                  }}
                >
                  全部知识点
                </button>
              )}
            </div>
          )}
          <div className={card}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-semibold">数学复查 · 已练 {data.logs.length} 题</h2>
              <select
                className={btn + ' bg-card'}
                aria-label="题库年级"
                value={grade}
                disabled={busy}
                onChange={e => {
                  notify('')
                  setGrade(e.target.value)
                }}
              >
                {['七年级', '八年级', '九年级'].map(g => (
                  <option key={g}>{g}</option>
                ))}
              </select>
            </div>
            {!result &&
              (q ? (
                <>
                  <p className={muted}>
                    {q.name} · {q.reason} ·{' '}
                    {q.difficulty === 1 ? '基础' : q.difficulty === 5 ? '进阶' : '挑战'}
                  </p>
                  {data.selection && <SelectionDetails plan={data.selection} />}
                  {data.selection?.mode === 'agent' ? (
                    <p className={muted}>本轮建议 · {data.selection.help}，每次答题后重新筛选。</p>
                  ) : data.agent_enabled && data.personal_ready === false ? (
                    <p className={muted}>
                      正在本地选题。要让智能体制定练习策略，请先
                      <a className="ml-1 text-primary underline" href="/settings/personal-models">
                        配置我的模型
                      </a>
                      。
                    </p>
                  ) : (
                    data.agent_enabled && (
                      <div className="flex flex-wrap items-center gap-3">
                        <button
                          type="button"
                          className={btn + ' text-primary'}
                          disabled={busy}
                          onClick={() => void startRound()}
                        >
                          {planning ? '正在制定策略…' : '智能选题'}
                        </button>
                        <span className={muted}>
                          点击后将脱敏诊断摘要发给个人模型，制定最多 5 题的练习策略。
                        </span>
                      </div>
                    )
                  )}
                  {notice && (
                    <p role="status" className={muted}>
                      {notice}
                    </p>
                  )}
                  <MarkdownRenderer content={q.text} />
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={auto}
                      disabled={busy}
                      onChange={e => setAuto(e.target.checked)}
                    />
                    允许根据本次复查给出教学建议并调整本章后续顺序
                  </label>
                  {auto && (
                    <p className="text-xs text-muted-foreground">
                      {data.agent_enabled === false
                        ? '已关闭摘要外发，仅使用本地规则。'
                        : '如已配置个人模型并允许外发，将发送脱敏诊断摘要。可在「学习诊断 → 诊断与推荐练习」关闭。'}
                    </p>
                  )}
                  <div className="flex gap-3">
                    {['A', 'B', 'C', 'D'].map(a => (
                      <button
                        type="button"
                        key={a}
                        className={btn + ' flex-1'}
                        disabled={busy}
                        onClick={() => void submit(q.pid, a)}
                      >
                        {a}
                      </button>
                    ))}
                  </div>
                  <p className={muted}>
                    {planning
                      ? '正在分析近期表现…'
                      : busy
                        ? '正在保存并更新预测…'
                        : '点击选项即提交。按本项目知识点、前置关系和近期作答推荐，排除已做题。'}
                  </p>
                </>
              ) : (
                <p>
                  {data.pending
                    ? '请先完成或暂缓待答任务。'
                    : data.matched.length
                      ? '当前年级暂无合适的新单选题，可切换年级或继续项目练习。'
                      : '未找到可可靠匹配的知识点。可继续使用项目练习和津津陪学。'}
                </p>
              ))}
          </div>
          <details className={card}>
            <summary className="cursor-pointer">知识点与推荐依据 · {data.matched.length}</summary>
            {data.matched.map(m => (
              <div key={m.name}>
                <b>{m.name}</b>
                <p className={muted}>
                  {m.source} → {m.reason} ·{' '}
                  {m.date ? m.date + ' 历史 ' + pct(m.value) : '历史未测量'} · 本项目练习 {m.recent}{' '}
                  次
                </p>
              </div>
            ))}
          </details>
          {surface === 'diagnosis' && <Archive h={data.history} />}
          <details className={card}>
            <summary className="cursor-pointer">题库作答与模型记录</summary>
            <p className={muted}>
              AKT {data.model} 试运行 · {data.rule}。AKT 根据作答历史和主知识点预测本题答对概率，BKT
              使用本项目题库独立序列和默认参数。两者均不直接计入掌握或个人训练。
            </p>
            {q && last?.next_pid === q.pid && (
              <p>上次作答后，AKT 对下一题的预测为 {pct(last.next_akt)}</p>
            )}
            {data.logs.map(r => (
              <details key={r.recommendation.pid}>
                <summary className="cursor-pointer">
                  {r.date} · {labels[r.surface || 'diagnosis']} · {r.recommendation.name} · #
                  {r.recommendation.pid}
                </summary>
                <MarkdownRenderer content={r.recommendation.text} />
                <Result r={r} />
              </details>
            ))}
          </details>
        </>
      )}
    </section>
  )
}
