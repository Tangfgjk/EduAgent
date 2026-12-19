import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import MathPractice from '@/components/learning/MathPractice'
import { projectRequest } from '@/lib/learning-project-api'

vi.mock('@/lib/learning-project-api', () => ({ projectRequest: vi.fn() }))
vi.mock('@/components/common/MarkdownRenderer', () => ({
  default: ({ content }: { content: string }) => <p>{content}</p>,
}))

const question = { name: '数轴', pid: 42, difficulty: 1, text: '试题内容' }
const selection = {
  mode: 'agent',
  label: '巩固基础',
  request: 'r1',
  count: 2,
  remaining: 2,
  prediction_status: 'ok',
  evaluated: 22,
  forecast: 0.76,
  recent: 2,
  effects: {},
}
const report = {
  available: true,
  agent_enabled: true,
  questions: [question],
  logs: [],
  matched: [],
  guidance: { review: [] },
  history: { days: [], count: 0, exams: 0 },
}

test('selection is explicit and submitting carries only the round reference', async () => {
  const request = vi.mocked(projectRequest)
  request
    .mockReset()
    .mockResolvedValueOnce(report)
    .mockResolvedValueOnce({ status: 'applied' })
    .mockResolvedValueOnce({ ...report, selection })
    .mockResolvedValueOnce({ selection, recommendation: question, key: 'A', answer: 'A' })
    .mockResolvedValue(report)
  render(<MathPractice endpoint="/topics/test/diagnosis" />)
  const choose = await screen.findByRole('button', { name: '智能选题' })
  expect(request).toHaveBeenCalledTimes(1)
  fireEvent.click(choose)
  expect(await screen.findByText(/智能体选题/)).toBeVisible()
  expect(request.mock.calls[1][0]).toMatch(/math\/round$/)
  fireEvent.click(screen.getByText(/智能体选题/))
  expect(screen.getByText(/已预测 22 题/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'A' }))
  await waitFor(() => expect(screen.getByText(/回答正确/)).toBeVisible())
  const sent = JSON.parse(String(request.mock.calls[3][1]?.body))
  expect(sent).toEqual({
    answer: 'A',
    pid: 42,
    grade: '七年级',
    objective: '',
    surface: 'diagnosis',
    round_id: 'r1',
    auto_plan: true,
  })
})

test('student can practice locally when diagnostic sharing is off', async () => {
  vi.mocked(projectRequest)
    .mockReset()
    .mockResolvedValue({ ...report, agent_enabled: false })
  render(<MathPractice endpoint="/topics/demo/diagnosis" />)
  expect(await screen.findByRole('button', { name: 'B' })).toBeEnabled()
  expect(screen.queryByRole('button', { name: '智能选题' })).toBeNull()
})

test('shared chat access does not enable external diagnostic calls', async () => {
  vi.mocked(projectRequest)
    .mockReset()
    .mockResolvedValue({ ...report, personal_ready: false })
  render(<MathPractice endpoint="/topics/demo/diagnosis" />)
  expect(await screen.findByRole('link', { name: '配置我的模型' })).toHaveAttribute(
    'href',
    '/settings/personal-models'
  )
  expect(screen.queryByRole('button', { name: '智能选题' })).toBeNull()
})
