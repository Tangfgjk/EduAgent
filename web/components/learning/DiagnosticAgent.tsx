'use client'
import { useEffect, useState } from 'react'
import { projectRequest } from '@/lib/learning-project-api'

type Decision = {
  request: string
  at: number
  status: string
  trigger: string
  fields: string[]
  model?: string
  provider?: string
  reason?: string
  action?: string
}
type AgentState = {
  enabled: boolean
  revision: number
  provider?: string
  history: Decision[]
}

export function decisionLabel(status?: string) {
  const labels: Record<string, string> = {
    applied: '已采用个人模型建议',
    disabled: '已关闭外发，使用本地规则',
    unavailable: '诊断摘要暂不可用，使用本地规则',
    not_applicable: '当前任务不适用，使用本地规则',
    unconfigured: '未配置个人模型，使用本地规则',
    rejected: '建议与学习顺序冲突，已拦截',
    failed: '模型调用失败，使用本地规则',
    invalid: '模型建议未通过校验，使用本地规则',
    timeout: '模型响应超时，使用本地规则',
    unapplied: '未应用模型建议',
  }
  return labels[status || ''] || ''
}

export default function DiagnosticAgent({
  endpoint,
  revision,
  historyRevision,
  onUpdated,
}: {
  endpoint: string
  revision?: number
  historyRevision?: number
  onUpdated: () => void
}) {
  const [state, setState] = useState<AgentState>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [refresh, reload] = useState(0)
  const url = endpoint + '/agent'
  useEffect(() => {
    let alive = true
    setError('')
    projectRequest<AgentState>(url, { cache: 'no-store' })
      .then(s => {
        if (alive && Array.isArray(s.history)) setState(s)
      })
      .catch(() => {
        if (alive) setError('无法读取教学决策设置，请刷新。')
      })
    return () => {
      alive = false
    }
  }, [url, revision, refresh, historyRevision])
  async function toggle() {
    if (!state || busy) return
    setBusy(true)
    try {
      setState(
        await projectRequest<AgentState>(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: !state.enabled, revision: state.revision }),
        })
      )
      setError('')
      onUpdated()
    } catch {
      setError('设置未保存。请刷新后再试。')
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="mb-4 space-y-2 rounded-2xl border border-border bg-card p-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <strong>个性化教学决策</strong>
          <p className="mt-1 text-xs text-muted-foreground">
            {!state
              ? error
                ? '暂时无法读取'
                : '正在读取设置…'
              : !state.enabled
                ? '仅本地处理'
                : state.provider
                  ? '使用我的模型 · ' + state.provider
                  : '仅本地处理，可前往「设置 → 我的模型」添加提供方'}
          </p>
        </div>
        {state && (
          <button
            type="button"
            disabled={busy}
            aria-pressed={state.enabled}
            onClick={() => void toggle()}
            className="rounded-lg border border-border px-3 py-2 hover:bg-muted disabled:opacity-50"
          >
            {state.enabled ? '关闭摘要外发' : '允许摘要外发'}
          </button>
        )}
      </div>
      {error && (
        <p role="alert">
          {error}{' '}
          <button type="button" className="underline" onClick={() => reload(x => x + 1)}>
            刷新设置
          </button>
        </p>
      )}
      <details>
        <summary className="cursor-pointer text-primary">
          发送范围与决策记录{state?.history.length ? ' · ' + state.history.length : ''}
        </summary>
        <p className="my-3 leading-6 text-muted-foreground">
          本项目开启后，点击智能选题、同意自动调整的推荐练习和个人训练规划可向自己的模型发送目标层级、近期表现、AKT
          与 BKT
          估计、帮助方式、先修关系、复习状态及策略效果摘要。仅用于选择练习目标和难度、决定如何学和是否调序。账号、原始对话、试卷、答案及完整向量均不在摘要中。关闭后保留本地规则。
        </p>
        {state && !state.history.length && <p>暂时没有决策记录。</p>}
        {state?.history.map(d => (
          <details key={d.request} className="border-t border-border py-2">
            <summary className="cursor-pointer">
              {new Date(d.at * 1000).toLocaleString('zh-CN')} ·{' '}
              {d.trigger === 'selection'
                ? '智能选题'
                : d.trigger === 'practice'
                  ? '推荐练习'
                  : '个人训练'}{' '}
              · {decisionLabel(d.status)}
            </summary>
            {d.reason && (
              <p className="my-2">
                {d.trigger === 'selection'
                  ? '练习策略'
                  : d.action === 'reorder'
                    ? '已调序'
                    : '保持计划'}{' '}
                · {d.reason}
              </p>
            )}
            {d.fields.length ? (
              <>
                <p>
                  {d.provider} · {d.model} · 请求字段（不含取值）
                </p>
                <details className="mt-1 text-xs leading-5 text-muted-foreground">
                  <summary className="cursor-pointer">查看 {d.fields.length} 个字段名</summary>
                  <ul className="mt-1 grid grid-cols-1 gap-x-4 sm:grid-cols-2">
                    {d.fields.map(field => (
                      <li key={field} className="break-all font-mono">
                        {field}
                      </li>
                    ))}
                  </ul>
                </details>
              </>
            ) : (
              <p className="text-muted-foreground">未发起外部请求</p>
            )}
          </details>
        ))}
      </details>
    </section>
  )
}
