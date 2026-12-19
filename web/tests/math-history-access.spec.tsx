import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import CapabilityGate from '@/components/access/CapabilityGate'
import LearningPage from '@/app/(workspace)/learning/page'

const state = vi.hoisted(() => ({ path: '/learning', model: false, restricted: false, request: vi.fn() }))
vi.mock('next/navigation', () => ({ usePathname: () => state.path }))
vi.mock('@/hooks/useModules', () => ({ useModules: () => ({ modules: [] }), moduleRouteAvailable: () => true }))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ loading: false, learningPolicy: state.restricted ? { allowedSurfaces: ['reading'] } : null }) }))
vi.mock('@/components/access/CapabilityAccessContext', () => ({
  useCapabilityAccess: () => ({ loading: false, has: () => state.model }),
}))
vi.mock('@/components/learning/UnifiedLearningHome', () => ({ default: () => <div>创建学习项目</div> }))
vi.mock('@/components/common/MarkdownRenderer', () => ({ default: () => null }))
vi.mock('@/lib/learning-project-api', () => ({ projectRequest: state.request }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))

beforeEach(() => {
  state.path = '/learning'
  state.model = false
  state.restricted = false
  state.request.mockReset()
})

test('student without a model can read past exams on the learning hub', async () => {
  state.request.mockResolvedValueOnce({
    available: true, exams: 1, count: 1,
    days: [{ date: '2025-06-01', ref: 'd', points: [[0.32, '方程']] }],
    papers: [{ date: '2025-06-01', ref: 'p', points: 3, items: [
      { number: 1, ref: 'q', points: 3, maximum: 3, text: '测试题', answer: 'A' },
    ] }],
  })
  render(<CapabilityGate><LearningPage /></CapabilityGate>)
  const summary = await screen.findByText(/历史数学诊断/)
  if (!summary.closest('details')?.open) fireEvent.click(summary)
  fireEvent.click(screen.getByText('查看历次考试和原始作答'))
  fireEvent.click(screen.getByText(/试卷记录/))
  fireEvent.click(screen.getByText(/第 1 题/))
  expect(screen.getByText(/作答 #q · A/)).toBeVisible()
  expect(screen.getByText('配置我的模型')).toBeVisible()
  expect(screen.queryByText('创建学习项目')).toBeNull()
  expect(screen.queryByRole('button', { name: '方程' })).toBeNull()
})

test('history errors allow retry and distinguish an empty archive', async () => {
  state.request.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({ available: false })
  render(<CapabilityGate><LearningPage /></CapabilityGate>)
  fireEvent.click(await screen.findByRole('button', { name: '重试' }))
  expect(await screen.findByText('当前账号暂无历史数学诊断记录。')).toBeVisible()
})

test.each(['/learning/new', '/learning/projects/p', '/chat'])('model still required on %s', path => {
  state.path = path
  render(<CapabilityGate><div>受限内容</div></CapabilityGate>)
  expect(screen.queryByText('受限内容')).toBeNull()
  expect(screen.getByText('配置我的模型')).toBeVisible()
  expect(state.request).not.toHaveBeenCalled()
})

test('configured students still reach the full learning hub', () => {
  state.model = true
  render(<CapabilityGate><LearningPage /></CapabilityGate>)
  expect(screen.getByText('创建学习项目')).toBeVisible()
})

test('no history fetch for a restricted learning policy', () => {
  state.restricted = true
  render(<CapabilityGate><LearningPage /></CapabilityGate>)
  expect(state.request).not.toHaveBeenCalled()
  expect(screen.queryByText(/当前账号暂无/)).toBeNull()
})

test('renders imported paragraphs, options and fenced fractions instead of escaped source', async () => {
  const text = String.raw`<p><math mathsize=\16px\" xmlns=\"http://www.w3.org/1998/Math/MathML\"><mo>-</mo><mfenced><mrow><mo>-</mo><mfrac><mn>1</mn><mn>3</mn></mfrac></mrow></mfenced></math>的倒数是( &nbsp; )</p><p>A.1</p><p>B.2</p><p>C.-3</p><p>D.3</p>"`
  state.request.mockResolvedValueOnce({
    available: true, exams: 1, count: 1, days: [],
    papers: [{ date: '2024-10-16', ref: 'p', points: 0, items: [
      { number: 1, ref: 'q', points: 0, maximum: 3, text, answer: '' },
    ] }],
  })
  const { container } = render(<CapabilityGate><LearningPage /></CapabilityGate>)
  fireEvent.click(await screen.findByText('查看历次考试和原始作答'))
  fireEvent.click(screen.getByText(/试卷记录/))
  fireEvent.click(screen.getByText(/第 1 题/))
  expect(container.textContent).not.toContain('<math')
  expect(container.textContent).not.toContain('&nbsp;')
  expect(container.querySelector('math')?.namespaceURI).toBe('http://www.w3.org/1998/Math/MathML')
  expect(container.querySelector('mfrac')?.children).toHaveLength(2)
  expect(Array.from(container.querySelectorAll('mo'), n => n.textContent)).toEqual(['-', '(', '-', ')'])
  expect(screen.getByText('D.3')).toBeVisible()
  expect(screen.getByText(/原卷未记录答案/)).toBeVisible()
})

test('groups the five stems of question 11 under a single shared score', async () => {
  state.request.mockResolvedValueOnce({
    available: true, exams: 1, count: 5, days: [],
    papers: [{ date: '2024-10-16', ref: 'p', points: 9, items: Array.from({ length: 5 }, (_, i) => ({
      number: '11', ref: String(i), points: 9, maximum: 15, text: '题干' + i, answer: '',
    })) }],
  })
  render(<CapabilityGate><LearningPage /></CapabilityGate>)
  fireEvent.click(await screen.findByText('查看历次考试和原始作答'))
  fireEvent.click(screen.getByText(/试卷记录/))
  fireEvent.click(screen.getByText(/第 11 题（共 5 小题）· 合计 9 \/ 15 分/))
  expect(screen.getAllByText(/题干/)).toHaveLength(5)
  expect(screen.getAllByText(/9 \/ 15 分/)).toHaveLength(1)
})
