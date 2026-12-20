import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import ChapterEvidence, { type ChapterContent } from '@/components/learning/ChapterEvidence'
import { projectRequest } from '@/lib/learning-project-api'

vi.mock('@/lib/learning-project-api', () => ({ projectRequest: vi.fn() }))

const material: ChapterContent = {
  chapter_id: 'm', content: 'text【S1】', signature: 'signed', created_at: 10, revision: 3,
  citations: [{id:'S1', title:'第十六份讲义', start:90000, end:90740, version:'doc'}],
  review: { approved:true, revisions:1, documents:16, hits:4, unreadable:0 },
}
describe('chapter evidence', () => {
  it('only reads the original on request and does not reuse it after revocation', async () => {
    const req = vi.mocked(projectRequest)
    req.mockResolvedValueOnce({before:'前文', quote:'原文证据', after:'后文'})
      .mockRejectedValueOnce(new Error('引用已过期'))
    render(<ChapterEvidence material={material} path="/topics/p/chapters/m" tr={zh=>zh} />)
    expect(req).not.toHaveBeenCalled()
    const btn = screen.getByRole('button', { name:/第十六份讲义/ })
    fireEvent.click(btn)
    expect((await screen.findByText('原文证据')).tagName).toBe('MARK')
    expect(req).toHaveBeenCalledWith('/topics/p/chapters/m/references/S1?signature=signed', {cache:'no-store'})
    fireEvent.click(btn)
    fireEvent.click(btn)
    expect((await screen.findByRole('alert')).textContent).toBe('引用已过期')
    expect(screen.queryByText('原文证据')).toBeNull()
  })
  it('distinguishes topic-only explanations from sourced lessons', () => {
    render(<ChapterEvidence material={{...material, citations:[], review:{...material.review,documents:0,hits:0}}} path="/chapter" tr={zh=>zh}/>)
    expect(screen.getByText(/按主题生成/)).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })
})

