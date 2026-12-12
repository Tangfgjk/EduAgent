'use client'
import { useState } from 'react'
import {
  type TaskSpec,
  type InquiryData,
  type Translate,
  inquiryButton as button,
  inquiryInput as input,
  newInquiryId,
} from '@/lib/inquiry-types'
export function blankInquiry(tr: Translate): TaskSpec {
  const ids = ['understand', 'make', 'improve']
  return {
    title: '',
    problem: '',
    deliverable: '',
    constraints: [],
    time_budget: '',
    criteria: [{ id: 'c1', description: '', rule: null }],
    milestones: ids.map((id, i) => ({
      id,
      title: [
        tr('明确问题', 'Clarify the problem'),
        tr('制作与检验', 'Create and test'),
        tr('修改与说明', 'Revise and explain'),
      ][i],
      deliverable: '',
      objective_ids: [],
      depends_on: i ? [ids[i - 1]] : [],
    })),
  }
}
export default function InquiryContractEditor({
  initial,
  objectives,
  busy,
  tr,
  onSave,
  onCancel,
}: {
  initial: TaskSpec
  objectives: InquiryData['objectives']
  busy: boolean
  tr: Translate
  onSave: (spec: TaskSpec) => void
  onCancel: () => void
}) {
  const [draft, setDraft] = useState<TaskSpec>(() => structuredClone(initial))
  const [constraintText, setConstraintText] = useState(initial.constraints.join('\n'))
  const change = (key: keyof TaskSpec, value: unknown) =>
    setDraft(old => ({ ...old, [key]: value }))
  function reorder(from: number, to: number) {
    const values = [...draft.milestones]
    const [moved] = values.splice(from, 1)
    values.splice(to, 0, moved)
    change(
      'milestones',
      values.map((m, i) => ({ ...m, depends_on: i ? [values[i - 1].id] : [] }))
    )
  }
  return (
    <form
      className="mx-auto max-w-3xl space-y-5 rounded-2xl border border-border bg-card p-5"
      onSubmit={e => {
        e.preventDefault()
        onSave(draft)
      }}
    >
      <h2 className="text-xl font-semibold">
        {tr('确认任务与完成标准', 'Confirm your task and criteria')}
      </h2>
      <p className="text-sm text-muted-foreground">
        {tr(
          '这是你的任务。可以修改津津的建议，也可以自己制定；作品标准和个人能力分别核查。上传资料不是必须的。',
          'This is your task. Edit the tutor proposal or design your own. Artifact quality and personal ability are checked separately. Materials are optional.'
        )}
      </p>
      <fieldset disabled={busy} className="space-y-4">
        <label className="block text-sm">
          {tr('任务名称', 'Task title')}
          <input
            required
            maxLength={160}
            value={draft.title}
            onChange={e => change('title', e.target.value)}
            className={input}
          />
        </label>
        <label className="block text-sm">
          {tr('要解决的问题', 'Problem to solve')}
          <textarea
            required
            rows={3}
            maxLength={3000}
            value={draft.problem}
            onChange={e => change('problem', e.target.value)}
            className={input}
          />
        </label>
        <label className="block text-sm">
          {tr('最终交付什么', 'Final deliverable')}
          <textarea
            required
            rows={2}
            maxLength={1500}
            value={draft.deliverable}
            onChange={e => change('deliverable', e.target.value)}
            className={input}
          />
        </label>
        <details className="rounded-xl bg-muted/40 p-3">
          <summary className="cursor-pointer text-sm">
            {tr('约束与时间（可选）', 'Constraints and time (optional)')}
          </summary>
          <label className="mt-3 block text-sm">
            {tr('约束条件，每行一项', 'Constraints, one per line')}
            <textarea
              maxLength={7200}
              rows={3}
              value={constraintText}
              onChange={e => {
                setConstraintText(e.target.value)
                change(
                  'constraints',
                  e.target.value.split('\n').filter(s => s.trim())
                )
              }}
              className={input}
            />
          </label>
          <label className="mt-3 block text-sm">
            {tr('可投入的时间', 'Time available')}
            <input
              value={draft.time_budget}
              maxLength={600}
              onChange={e => change('time_budget', e.target.value)}
              className={input}
            />
          </label>
        </details>
        <section className="space-y-3">
          <h3 className="font-medium">{tr('作品完成标准', 'Artifact criteria')}</h3>
          {draft.criteria.map((c, i) => (
            <div key={c.id} className="rounded-xl border border-border p-3">
              <label className="block text-sm">
                {tr('标准', 'Criterion')} {i + 1}
                <input
                  required
                  aria-label={tr('标准', 'Criterion') + ' ' + (i + 1)}
                  maxLength={600}
                  value={c.description}
                  onChange={e =>
                    change(
                      'criteria',
                      draft.criteria.map(v =>
                        v.id === c.id ? { ...v, description: e.target.value } : v
                      )
                    )
                  }
                  className={input}
                />
              </label>
              <div className="mt-2 flex flex-wrap gap-3 text-xs">
                <label>
                  <input
                    type="checkbox"
                    checked={!!c.rule}
                    onChange={e =>
                      change(
                        'criteria',
                        draft.criteria.map(v =>
                          v.id === c.id
                            ? {
                                ...v,
                                rule: e.target.checked
                                  ? { left: '', operator: 'le', right: '' }
                                  : null,
                              }
                            : v
                        )
                      )
                    }
                  />{' '}
                  {tr('使用数值检查', 'Use a numerical check')}
                </label>
                {draft.criteria.length > 1 && (
                  <button
                    type="button"
                    className="text-destructive"
                    onClick={() =>
                      change(
                        'criteria',
                        draft.criteria.filter(v => v.id !== c.id)
                      )
                    }
                  >
                    {tr('移除此标准', 'Remove criterion')}
                  </button>
                )}
              </div>
              {c.rule && (
                <div className="mt-3 grid gap-2 sm:grid-cols-[1fr_5rem_1fr]">
                  <input
                    required
                    aria-label={tr('左侧表达式', 'Left expression') + ' ' + (i + 1)}
                    maxLength={200}
                    value={c.rule.left}
                    placeholder="quantity * unit_cost"
                    onChange={e =>
                      change(
                        'criteria',
                        draft.criteria.map(v =>
                          v.id === c.id ? { ...v, rule: { ...c.rule!, left: e.target.value } } : v
                        )
                      )
                    }
                    className={input}
                  />
                  <select
                    aria-label={tr('比较关系', 'Comparison') + ' ' + (i + 1)}
                    value={c.rule.operator}
                    onChange={e =>
                      change(
                        'criteria',
                        draft.criteria.map(v =>
                          v.id === c.id
                            ? {
                                ...v,
                                rule: {
                                  ...c.rule!,
                                  operator: e.target.value as 'eq' | 'le' | 'ge',
                                },
                              }
                            : v
                        )
                      )
                    }
                    className={input}
                  >
                    <option value="eq">=</option>
                    <option value="le">≤</option>
                    <option value="ge">≥</option>
                  </select>
                  <input
                    required
                    aria-label={tr('右侧表达式', 'Right expression') + ' ' + (i + 1)}
                    maxLength={200}
                    placeholder="budget"
                    value={c.rule.right}
                    onChange={e =>
                      change(
                        'criteria',
                        draft.criteria.map(v =>
                          v.id === c.id ? { ...v, rule: { ...c.rule!, right: e.target.value } } : v
                        )
                      )
                    }
                    className={input}
                  />
                </div>
              )}
            </div>
          ))}
          <button
            type="button"
            className={button}
            disabled={draft.criteria.length >= 12}
            onClick={() =>
              change('criteria', [
                ...draft.criteria,
                { id: newInquiryId('c'), description: '', rule: null },
              ])
            }
          >
            {tr('添加标准', 'Add criterion')}
          </button>
          <p className="text-xs text-muted-foreground">
            {tr(
              '数值检查只验证你填写的数据与公式；开放内容由模型提出有依据的修改建议，不等于事实或能力认证。',
              'Numerical checks compare your entered values and formulas. Model reviews offer evidence-linked suggestions, not certified facts or ability.'
            )}
          </p>
        </section>
        <section className="space-y-3">
          <h3 className="font-medium">{tr('里程碑与阶段作品', 'Milestones and deliverables')}</h3>
          {draft.milestones.map((m, i) => (
            <div key={m.id} className="rounded-xl border border-border p-4">
              <div className="flex items-center gap-2">
                <span className="text-sm text-muted-foreground">{i + 1}</span>
                <input
                  required
                  aria-label={tr('里程碑名称', 'Milestone title') + ' ' + (i + 1)}
                  value={m.title}
                  maxLength={120}
                  onChange={e =>
                    change(
                      'milestones',
                      draft.milestones.map(v =>
                        v.id === m.id ? { ...v, title: e.target.value } : v
                      )
                    )
                  }
                  className={input + ' !mt-0'}
                />
              </div>
              <label className="mt-3 block text-sm">
                {tr('这一阶段保存什么', 'What to save at this stage')}
                <textarea
                  required
                  rows={2}
                  maxLength={1000}
                  value={m.deliverable}
                  onChange={e =>
                    change(
                      'milestones',
                      draft.milestones.map(v =>
                        v.id === m.id ? { ...v, deliverable: e.target.value } : v
                      )
                    )
                  }
                  className={input}
                />
              </label>
              <details className="mt-3 text-sm">
                <summary className="cursor-pointer">
                  {tr('关联知识点（可选）', 'Related objectives (optional)')} ·{' '}
                  {m.objective_ids.length}
                </summary>
                <div className="mt-2 flex flex-wrap gap-3">
                  {objectives.map(o => (
                    <label key={o.id}>
                      <input
                        type="checkbox"
                        checked={m.objective_ids.includes(o.id)}
                        onChange={e =>
                          change(
                            'milestones',
                            draft.milestones.map(v =>
                              v.id === m.id
                                ? {
                                    ...v,
                                    objective_ids: e.target.checked
                                      ? [...v.objective_ids, o.id]
                                      : v.objective_ids.filter(k => k !== o.id),
                                  }
                                : v
                            )
                          )
                        }
                      />{' '}
                      {o.name}
                    </label>
                  ))}
                </div>
              </details>
              <div className="mt-3 flex flex-wrap gap-2 text-xs">
                <button
                  type="button"
                  disabled={i === 0}
                  className={button}
                  onClick={() => reorder(i, i - 1)}
                >
                  {tr('上移', 'Move up')}
                </button>
                <button
                  type="button"
                  disabled={i === draft.milestones.length - 1}
                  className={button}
                  onClick={() => reorder(i, i + 1)}
                >
                  {tr('下移', 'Move down')}
                </button>
                {draft.milestones.length > 1 && (
                  <button
                    type="button"
                    className={button}
                    onClick={() => {
                      const rest = draft.milestones.filter(v => v.id !== m.id)
                      change(
                        'milestones',
                        rest.map(v => ({ ...v, depends_on: v.depends_on.filter(k => k !== m.id) }))
                      )
                    }}
                  >
                    {tr('移除此阶段', 'Remove milestone')}
                  </button>
                )}
                {i > 0 && (
                  <label className="self-center">
                    <input
                      type="checkbox"
                      checked={m.depends_on.includes(draft.milestones[i - 1].id)}
                      onChange={e =>
                        change(
                          'milestones',
                          draft.milestones.map(v =>
                            v.id === m.id
                              ? {
                                  ...v,
                                  depends_on: e.target.checked ? [draft.milestones[i - 1].id] : [],
                                }
                              : v
                          )
                        )
                      }
                    />{' '}
                    {tr('接在上一阶段之后', 'After the previous milestone')}
                  </label>
                )}
              </div>
            </div>
          ))}
          <button
            type="button"
            className={button}
            disabled={draft.milestones.length >= 10}
            onClick={() =>
              change('milestones', [
                ...draft.milestones,
                {
                  id: newInquiryId('m'),
                  title: '',
                  deliverable: '',
                  objective_ids: [],
                  depends_on: [],
                },
              ])
            }
          >
            {tr('添加里程碑', 'Add milestone')}
          </button>
        </section>
      </fieldset>
      <p className="text-sm text-muted-foreground">
        {tr(
          '改变任务标准会建立新契约版本，阶段重新待确认，作品和旧评审均保留。',
          'Changing task criteria creates a new contract revision and resets milestone confirmation while preserving artifacts and reviews.'
        )}
      </p>
      <div className="flex flex-wrap gap-3">
        <button
          type="submit"
          disabled={busy}
          className={button + ' bg-primary text-primary-foreground'}
        >
          {tr('确认并开始任务', 'Confirm and start task')}
        </button>
        <button type="button" disabled={busy} className={button} onClick={onCancel}>
          {tr('取消编辑', 'Cancel editing')}
        </button>
      </div>
    </form>
  )
}
