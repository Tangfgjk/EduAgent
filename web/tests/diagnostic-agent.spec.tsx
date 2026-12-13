import { render, screen, fireEvent } from '@testing-library/react'
import { test, expect, vi } from 'vitest'
import DiagnosticAgent from '@/components/learning/DiagnosticAgent'
const { request } = vi.hoisted(() => ({ request: vi.fn() }))
vi.mock('@/lib/learning-project-api', () => ({ projectRequest: request }))
const data = {
  enabled: true,
  provider: 'deepseek',
  revision: 4,
  history: [
    {
      request: 'a',
      trigger: 'practice',
      at: 1,
      status: 'applied',
      action: 'keep',
      reason: '先换题核查',
      provider: 'deepseek',
      model: 'model-test',
      fields: ['math.akt.before', 'support.level'],
    },
  ],
}
test('show the field log and disable external summaries for this project', async () => {
  request.mockResolvedValueOnce(data).mockResolvedValueOnce({ ...data, enabled: false })
  const updated = vi.fn()
  render(<DiagnosticAgent endpoint="/p/diagnosis" onUpdated={updated} />)
  fireEvent.click(await screen.findByText(/发送范围与决策记录 · 1/))
  fireEvent.click(screen.getByText(/已采用个人模型建议/))
  expect(screen.getByText(/math.akt.before/)).toBeTruthy()
  expect(screen.getByText(/先换题核查/)).toBeTruthy()
  fireEvent.click(screen.getByText('关闭摘要外发'))
  await screen.findByText('允许摘要外发')
  expect(request.mock.calls[1][0]).toBe('/p/diagnosis/agent')
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({ enabled: false, revision: 4 })
  expect(updated).toHaveBeenCalledOnce()
})
test('a failed save does not signal successful opt out', async () => {
  request.mockReset().mockResolvedValueOnce(data).mockRejectedValueOnce(new Error())
  render(<DiagnosticAgent endpoint="/p/diagnosis" onUpdated={vi.fn()} />)
  fireEvent.click(await screen.findByText('关闭摘要外发'))
  await screen.findByRole('alert')
  expect(screen.getByText('关闭摘要外发')).toBeTruthy()
})
