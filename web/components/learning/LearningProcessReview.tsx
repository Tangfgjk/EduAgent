'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { useTranslation } from 'react-i18next'
import { projectEndpoint, projectRequest } from '@/lib/learning-project-api'
import { masterySessionRoute } from '@/lib/learning-routes'

type Kind = 'plan' | 'monitor' | 'reflect' | 'adjust'
type Entry = {
  id: string
  text: string
  next_step: string
  at: number
  basis: string
  session_id: string
  turn_id: string
  goal_version?: number
}
type Review = {
  source_revision: number
  goal_version: number
  recent_notes: (Entry & { kind: Kind })[]
  categories: { id: string; count: number; status: string; recent: Entry[] }[]
}
const button = 'rounded-lg border border-border px-3 py-2 text-sm disabled:opacity-50'
export default function LearningProcessReview({ pathId }: { pathId: string }) {
  return <ReviewEditor key={pathId} pathId={pathId} />
}
function ReviewEditor({ pathId }: { pathId: string }) {
  const { t } = useTranslation()
  const [data, setData] = useState<Review | null>(null)
  const [kind, setKind] = useState<Kind>('reflect')
  const [text, setText] = useState(''),
    [nextStep, setNextStep] = useState('')
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false),
    [saved, setSaved] = useState(false)
  const generation = useRef(0)
  const request = useRef<{ payload: string; id: string } | null>(null)
  const endpoint = projectEndpoint(pathId) + '/learning-process'
  const load = useCallback(async () => {
    const version = ++generation.current
    try {
      const value = await projectRequest<Review>(endpoint)
      if (version !== generation.current) return
      setData(value)
      setError('')
    } catch (e) {
      if (version === generation.current) setError(e instanceof Error ? e.message : String(e))
    }
  }, [endpoint])
  useEffect(() => {
    void load()
    return () => {
      generation.current++
    }
  }, [load])
  async function save() {
    if (!data || !text.trim() || busy) return
    const token = generation.current
    const payload = {
      source_revision: data.source_revision,
      kind,
      text: text.trim(),
      next_step: nextStep.trim(),
    }
    const serialized = JSON.stringify(payload)
    if (request.current?.payload !== serialized)
      request.current = {
        payload: serialized,
        id:
          globalThis.crypto?.randomUUID?.() ||
          'review-' + Date.now() + '-' + Math.random().toString(36).slice(2),
      }
    setBusy(true)
    setError('')
    setSaved(false)
    try {
      const value = await projectRequest<Review>(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...payload, request_id: request.current.id }),
      })
      if (token !== generation.current) return
      setData(value)
      setText('')
      setNextStep('')
      setSaved(true)
      request.current = null
    } catch (e) {
      if (token === generation.current) setError(e instanceof Error ? e.message : String(e))
    } finally {
      if (token === generation.current) setBusy(false)
    }
  }
  return (
    <section className="mx-auto max-w-3xl space-y-5" aria-label={t('learningProcess.title')}>
      <div className="rounded-2xl border border-border bg-card p-5">
        <h2 className="font-semibold">{t('learningProcess.title')}</h2>
        <p className="mt-2 text-sm text-muted-foreground">{t('learningProcess.description')}</p>
        <p className="mt-2 text-sm text-muted-foreground">{t('learningProcess.helpRule')}</p>
      </div>
      {error && (
        <div role="alert" className="text-sm text-destructive">
          {error}
          <button disabled={busy} className={button + ' ml-2'} onClick={() => void load()}>
            {t('learningProcess.refresh')}
          </button>
        </div>
      )}
      {!data && !error && <p role="status">{t('learningProcess.loading')}</p>}
      {data && (
        <>
          <div className="grid gap-3 sm:grid-cols-2">
            {data.categories.map(category => (
              <article key={category.id} className="rounded-2xl border border-border bg-card p-4">
                <h3 className="font-medium">{t('learningProcess.category.' + category.id)}</h3>
                <p className="mt-2 text-sm">
                  {category.count
                    ? t('learningProcess.recorded', { count: category.count })
                    : t('learningProcess.unknown')}
                </p>
                {!!category.recent.length && (
                  <details className="mt-3 text-sm">
                    <summary className="cursor-pointer">{t('learningProcess.sources')}</summary>
                    {category.recent.map(entry => (
                      <div key={entry.id} className="mt-3 border-t border-border pt-3">
                        <p className="text-xs text-muted-foreground">
                          {t('learningProcess.basis.' + entry.basis)} ·{' '}
                          {new Date(entry.at * 1000).toLocaleString()}
                        </p>
                        <p className="mt-1 whitespace-pre-wrap break-words">{entry.text}</p>
                        {entry.next_step && (
                          <p className="mt-1 whitespace-pre-wrap break-words">
                            {t('learningProcess.nextStep')}：{entry.next_step}
                          </p>
                        )}
                        {entry.session_id && (
                          <Link
                            className="mt-2 inline-block text-primary underline"
                            href={masterySessionRoute(pathId, entry.session_id)}
                          >
                            {t('learningProcess.conversation')}
                          </Link>
                        )}
                        {entry.turn_id && (
                          <p className="mt-1 break-all text-xs text-muted-foreground">
                            {t('learningProcess.turn')}：{entry.turn_id}
                          </p>
                        )}
                      </div>
                    ))}
                  </details>
                )}
              </article>
            ))}
          </div>
          <form
            className="space-y-4 rounded-2xl border border-border bg-card p-5"
            onSubmit={e => {
              e.preventDefault()
              void save()
            }}
          >
            <h3 className="font-medium">{t('learningProcess.add')}</h3>
            <label className="block text-sm">
              {t('learningProcess.kind')}
              <select
                disabled={busy}
                value={kind}
                onChange={e => {
                  setKind(e.target.value as Kind)
                  setSaved(false)
                }}
                className="ml-3 rounded-lg border border-border bg-background p-2"
              >
                {(['plan', 'monitor', 'reflect', 'adjust'] as const).map(k => (
                  <option key={k} value={k}>
                    {t('learningProcess.kind.' + k)}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-sm">
              {t('learningProcess.text')}
              <textarea
                disabled={busy}
                value={text}
                onChange={e => {
                  setText(e.target.value)
                  setSaved(false)
                }}
                maxLength={1500}
                rows={3}
                placeholder={t('learningProcess.prompt.' + kind)}
                className="mt-2 block w-full rounded-xl border border-border bg-background p-3"
              />
            </label>
            <label className="block text-sm">
              {t('learningProcess.nextStep')}
              <textarea
                disabled={busy}
                value={nextStep}
                onChange={e => setNextStep(e.target.value)}
                maxLength={600}
                rows={2}
                className="mt-2 block w-full rounded-xl border border-border bg-background p-3"
              />
            </label>
            <p className="text-xs text-muted-foreground">{t('learningProcess.optional')}</p>
            <button
              type="submit"
              disabled={busy || !text.trim()}
              className={button + ' bg-primary text-primary-foreground'}
            >
              {t(busy ? 'learningProcess.saving' : 'learningProcess.save')}
            </button>
            {saved && (
              <p role="status" className="text-sm">
                {t('learningProcess.saved')}
              </p>
            )}
          </form>
        </>
      )}
    </section>
  )
}
