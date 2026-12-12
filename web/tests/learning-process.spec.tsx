import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import LearningProcessReview from '@/components/learning/LearningProcessReview'
import { initI18n, ensureLanguage } from '@/i18n/init'
const translations = initI18n('zh')
const m = vi.hoisted(() => ({ request: vi.fn() }))
vi.mock('@/lib/learning-project-api', () => ({
  projectEndpoint: (p: string) => '/projects/' + p,
  projectRequest: (...args: unknown[]) => m.request(...args),
}))
const empty = {
  source_revision: 3,
  goal_version: 0,
  recent_notes: [],
  categories: ['goal_setting', 'help_seeking', 'monitoring', 'adjustment'].map(id => ({
    id,
    count: 0,
    status: 'unknown',
    recent: [],
  })),
}
beforeEach(async () => {
  await ensureLanguage('zh')
  await translations.changeLanguage('zh')
  m.request.mockReset()
  m.request.mockResolvedValue(empty)
})
it('keeps missing evidence unknown and help-seeking unpenalized', async () => {
  render(<LearningProcessReview pathId="p" />)
  expect(await screen.findAllByText('尚无记录，情况未知')).toHaveLength(4)
  expect(screen.getByText(/合理求助也是自主学习/)).toBeVisible()
  expect(screen.queryByText(/自主性.*[0-9]/)).toBeNull()
})
it('saves learner-authored text with revision and retry identity', async () => {
  render(<LearningProcessReview pathId="p" />)
  const text = await screen.findByRole('textbox', { name: '我的记录' })
  fireEvent.change(text, { target: { value: '先检查是否理解，再请求例子' } })
  fireEvent.change(screen.getByRole('textbox', { name: '我下一步打算（可选）' }), {
    target: { value: '换一道题独立试试' },
  })
  fireEvent.click(screen.getByRole('button', { name: '保存学习回顾' }))
  expect(await screen.findByText(/下一次陪学会参考/)).toBeVisible()
  expect(m.request).toHaveBeenCalledWith(
    '/projects/p/learning-process',
    expect.objectContaining({ method: 'POST', body: expect.any(String) })
  )
  const body = JSON.parse(m.request.mock.calls.find(c => c[1]?.method === 'POST')![1].body)
  expect(body).toMatchObject({
    source_revision: 3,
    kind: 'reflect',
    text: '先检查是否理解，再请求例子',
    next_step: '换一道题独立试试',
  })
  expect(body.request_id.length).toBeGreaterThanOrEqual(8)
  expect(text).toHaveValue('')
})
it('retains the draft on conflict and refreshes the revision before retry', async () => {
  m.request.mockImplementation(async (_path: string, init?: RequestInit) => {
    if (init?.method === 'POST') throw new Error('学习记录已更新')
    return empty
  })
  render(<LearningProcessReview pathId="p" />)
  const text = await screen.findByRole('textbox', { name: '我的记录' })
  fireEvent.change(text, { target: { value: '仍不确定如何检查' } })
  fireEvent.click(screen.getByRole('button', { name: '保存学习回顾' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('学习记录已更新')
  expect(text).toHaveValue('仍不确定如何检查')
  m.request.mockResolvedValue({ ...empty, source_revision: 4 })
  fireEvent.click(screen.getByRole('button', { name: '刷新记录（保留输入）' }))
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  expect(text).toHaveValue('仍不确定如何检查')
  fireEvent.click(screen.getByRole('button', { name: '保存学习回顾' }))
  await screen.findByText(/下一次陪学会参考/)
  const calls = m.request.mock.calls.filter(c => c[1]?.method === 'POST')
  expect(JSON.parse(calls[1][1].body).source_revision).toBe(4)
})
it('fences old project responses and never shows their private notes in a different project', async () => {
  let resolve!: (v: unknown) => void
  m.request.mockImplementation((path: string) =>
    path.includes('/p/')
      ? new Promise(done => {
          resolve = done
        })
      : Promise.resolve(empty)
  )
  const view = render(<LearningProcessReview pathId="p" />)
  view.rerender(<LearningProcessReview pathId="other" />)
  await screen.findAllByText('尚无记录，情况未知')
  await act(async () =>
    resolve({
      ...empty,
      categories: [
        {
          id: 'monitoring',
          count: 1,
          recent: [
            { id: 'private', text: 'other private note', at: 2, basis: 'learner_self_report' },
          ],
        },
      ],
    })
  )
  expect(screen.queryByText('other private note')).toBeNull()
})
