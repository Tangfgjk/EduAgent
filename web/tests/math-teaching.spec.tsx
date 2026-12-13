import { render, screen, fireEvent } from '@testing-library/react'
import { test, expect, vi } from 'vitest'
import MathPractice from '@/components/learning/MathPractice'

const { request } = vi.hoisted(() => ({ request: vi.fn() }))
vi.mock('@/lib/learning-project-api', () => ({
  projectRequest: request,
  projectEndpoint: (id: string) => '/topics/' + id,
}))
vi.mock('@/components/common/MarkdownRenderer', () => ({
  default: ({ content }: { content: string }) => <p>{content}</p>,
}))
const q = { text: '复查题', pid: 9, name: '方程', difficulty: 1 }
const report = {
  available: true,
  matched: [],
  questions: [q],
  history: { days: [] },
  logs: [],
  guidance: { objective: 'a', name: '方程', review: [], suggestion: '先核查' },
}
test.each(['tutor', 'classroom', 'teach_ai'] as const)(
  'bound recommendation from %s',
  async surface => {
    request.mockImplementation(async (_: string, init: RequestInit) =>
      init.method
        ? {
            primary: '方程',
            answer: 'B',
            key: 'B',
            recommendation: q,
            planning: { action: 'keep', reason: '保持安排' },
          }
        : report
    )
    render(<MathPractice endpoint="/topics/p/diagnosis" objective="a" surface={surface} />)
    await screen.findByText('复查题')
    expect(request.mock.calls[0][0]).toContain('objective=a&surface=' + surface)
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'B' }))
    await screen.findByText(/保持安排/)
    expect(JSON.parse(request.mock.calls[1][1].body)).toMatchObject({
      objective: 'a',
      surface,
      auto_plan: false,
      answer: 'B',
    })
  }
)
test('preserve pending question', async () => {
  request.mockResolvedValue({ ...report, questions: [], pending: true })
  render(<MathPractice endpoint="/topics/p/diagnosis" />)
  await screen.findByText(/暂缓待答任务/)
  expect(screen.queryByRole('button', { name: 'B' })).toBeNull()
})
test('refresh the source revision after practice or changing help', async () => {
  const onUpdated = vi.fn()
  request.mockImplementation(async (_: string, init: RequestInit) =>
    init.method ? { answer: 'A', key: 'A', recommendation: q } : report
  )
  render(<MathPractice endpoint="/topics/p/diagnosis" onUpdated={onUpdated} />)
  fireEvent.click(await screen.findByRole('button', { name: 'A' }))
  await screen.findByText(/回答正确/)
  expect(onUpdated).toHaveBeenCalledTimes(1)
  fireEvent.click(await screen.findByText(/调整帮助/))
  fireEvent.click(screen.getByRole('button', { name: '恢复帮助' }))
  await screen.findByText('先核查')
  expect(onUpdated).toHaveBeenCalledTimes(2)
})
