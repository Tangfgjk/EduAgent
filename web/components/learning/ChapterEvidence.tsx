'use client'

import { useEffect, useRef, useState } from 'react'
import { projectRequest } from '@/lib/learning-project-api'

export type ChapterContent = {
  chapter_id: string
  content: string
  created_at: number
  signature: string
  revision: number
  citations: { id: string; title: string; version: string; start: number; end: number }[]
  review: { approved: boolean; revisions: number; hits: number; documents: number; unreadable: number }
}

type Original = { before: string; quote: string; after: string }
export default function ChapterEvidence({ material, path, tr }: {
  material: ChapterContent
  path: string
  tr: (zh: string, en: string) => string
}) {
  const [selected, setSelected] = useState('')
  const [original, setOriginal] = useState<Original>()
  const [error, setError] = useState('')
  const sequence = useRef(0)
  const { review, revision, citations } = material
  const activeCitation = selected ? citations.find(hit => hit.id === selected) : undefined
  useEffect(() => {
    const seq = sequence
    return () => {
      seq.current++
    }
  }, [])
  async function show(id: string) {
    const request = ++sequence.current
    setOriginal(undefined)
    setError('')
    setSelected(id === selected ? '' : id)
    if (id === selected) return
    try {
      const data = await projectRequest<Original>(
        path + '/references/' + encodeURIComponent(id) + '?signature=' + encodeURIComponent(material.signature),
        { cache: 'no-store' }
      )
      if (request === sequence.current) setOriginal(data)
    } catch (reason) {
      if (request === sequence.current)
        setError(reason instanceof Error ? reason.message : tr('原文已不可用', 'Source unavailable'))
    }
  }
  return (
    <aside className="mb-5 rounded-xl border border-border bg-muted/30 px-4 py-3 text-sm">
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span className="font-medium text-primary">{tr('已通过 AI 审校', 'AI reviewed')}</span>
        {review.revisions > 0 && <span>{tr('修订次数', 'Revisions')} {review.revisions}</span>}
        <span>{review.hits > 0
          ? tr('资料版本', 'Sources v') + ' ' + revision + ' · ' + review.hits + tr(' 个候选片段', ' candidate excerpts')
          : review.documents > 0
            ? tr('未检索到匹配片段，按主题生成', 'No matching passages. Generated from the topic.')
            : tr('按主题生成，未引用资料', 'Generated from the topic without citations')}</span>
      </p>
      {review.unreadable > 0 && <p className="mt-2 text-xs">{review.unreadable}
        {tr(' 份资料没有可读正文，本次未引用。', ' sources had no readable text and were omitted.')}</p>}
      {!!citations.length && (
        <div className="mt-2 flex flex-wrap gap-2">
          {citations.map(hit => (
            <button type="button" key={hit.id} aria-expanded={selected === hit.id}
              className="max-w-full break-all rounded-lg border border-border bg-card px-2 py-1 text-left text-xs text-primary hover:bg-muted"
              onClick={() => void show(hit.id)}>
              【{hit.id}】{hit.title} · {tr('查看原文', 'View source')}
            </button>
          ))}
        </div>
      )}
      {selected && <div className="mt-3 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-background p-3 text-sm leading-7">
        {error ? <p role="alert">{error}</p> : original ? <>
          <p className="mb-1 text-xs text-muted-foreground">{activeCitation && (
            tr('解析文本 · 第 ', 'Extracted text · ') + (activeCitation.start + 1) + '–' + activeCitation.end + tr(' 字符', ' characters')
          )}</p>
          {original.before}<mark className="bg-amber-200/70 text-inherit dark:bg-amber-700/50">{original.quote}</mark>{original.after}
        </> : <span role="status">{tr('正在核对原文…', 'Checking source…')}</span>}
      </div>}
    </aside>
  )
}
