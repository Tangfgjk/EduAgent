import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import InquiryWorkspace from '@/components/learning/InquiryWorkspace'
import InquiryContractEditor from '@/components/learning/InquiryContractEditor'
import type { InquiryData, TaskSpec } from '@/lib/inquiry-types'
const m = vi.hoisted(() => ({
  request: vi.fn(),
  push: vi.fn(),
  replace: vi.fn(),
  pathId: 'p',
  prompt: vi.fn(),
}))
vi.mock('next/navigation', () => ({
  useParams: () => ({ pathId: m.pathId }),
  useRouter: () => ({ push: m.push, replace: m.replace }),
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ i18n: { language: 'zh' } }) }))
vi.mock('@/components/learning/LearningShell', () => ({
  LearningShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))
vi.mock('@/components/common/MarkdownRenderer', () => ({
  default: ({ content }: { content: string }) => <div>{content}</div>,
}))
vi.mock('@/lib/learning-project-api', () => ({
  projectEndpoint: (id: string) => '/topics/' + id,
  projectRequest: (...args: unknown[]) => m.request(...args),
  learningProjectRoute: (id: string) => '/learning/projects/' + id,
}))
vi.mock('@/lib/pending-prompt', () => ({ setPendingPrompt: m.prompt }))
const spec: TaskSpec = {
  title: '义卖方案',
  problem: '比较选择',
  deliverable: '方案与解释',
  time_budget: '',
  constraints: [],
  criteria: [{ id: 'c', description: '给出依据', rule: null }],
  milestones: [
    {
      id: 'm1',
      title: '制作方案',
      deliverable: '初稿与假设',
      objective_ids: ['k'],
      depends_on: [],
    },
    {
      id: 'm2',
      title: '检验改进',
      deliverable: '改进稿',
      objective_ids: ['k'],
      depends_on: ['m1'],
    },
  ],
}
const initial: InquiryData = {
  project_id: 'p',
  project_name: '方程学习',
  source_revision: 7,
  active_task_id: 'task',
  objectives: [{ id: 'k', name: '建模', module_id: 'm' }],
  tasks: [{ id: 'task', title: '义卖方案', state: 'active', updated_at: 1 }],
  task: {
    id: 'task',
    version: 1,
    state: 'active',
    proposal: null,
    proposal_authority: 'learner',
    proposal_source: { session_id: '', turn_id: '' },
    contract: { version: 1, spec, at: 1 },
    contract_history: [{ version: 1, spec, at: 1 }],
    context_changed: false,
    current_milestone: 'm1',
    milestone_states: { m1: 'in_progress', m2: 'todo' },
    artifact: {
      version: 1,
      milestone_id: 'm1',
      parent: 0,
      content: '保存的初稿',
      values: { cost: '80' },
      source_ids: [],
      contribution: 'ai_generated',
      note: '',
      digest: 'digest',
      contract_version: 1,
      at: 1,
      session_id: 's',
      turn_id: 't',
    },
    artifact_history: [
      {
        version: 1,
        milestone_id: 'm1',
        parent: 0,
        source_ids: [],
        contribution: 'ai_generated',
        note: '',
        digest: 'digest',
        contract_version: 1,
        at: 1,
        session_id: 's',
        turn_id: 't',
      },
    ],
    reviews: [],
    abilities: [{ id: 'k', name: '建模', status: 'needs_confirmation', next_check: '独立核查' }],
    decisions: [],
    activities: [],
  },
}
beforeEach(() => {
  m.pathId = 'p'
  m.request.mockReset()
  m.push.mockReset()
  m.prompt.mockReset()
  m.request.mockImplementation(async (path: string) =>
    path.endsWith('/jobs') ? [] : structuredClone(initial)
  )
})
it('separates artifact and ability and shows one main activity at a time', async () => {
  render(<InquiryWorkspace />)
  expect(await screen.findByRole('textbox', { name: '作品正文' })).toHaveValue('保存的初稿')
  expect(screen.queryByText('个人能力看真实表现')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '个人能力确认' }))
  expect(screen.getByText('还需个人独立表现确认')).toBeVisible()
  expect(screen.queryByRole('textbox', { name: '作品正文' })).toBeNull()
})
it('retains draft and original parent after a conflicting save and refresh', async () => {
  m.request.mockImplementation(async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST') throw new Error('作品已有新版本')
    return path.endsWith('/jobs') ? [] : structuredClone(initial)
  })
  render(<InquiryWorkspace />)
  const editor = await screen.findByRole('textbox', { name: '作品正文' })
  fireEvent.change(editor, { target: { value: '我的尚未保存修改' } })
  fireEvent.click(screen.getByRole('button', { name: '保存作品版本' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('作品已有新版本')
  expect(editor).toHaveValue('我的尚未保存修改')
  const newer = structuredClone(initial)
  newer.source_revision = 9
  newer.task!.artifact!.version = 2
  m.request.mockImplementation(async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST') throw new Error('作品已有新版本')
    return path.endsWith('/jobs') ? [] : newer
  })
  fireEvent.click(screen.getByRole('button', { name: '刷新（保留草稿）' }))
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  expect(editor).toHaveValue('我的尚未保存修改')
  fireEvent.click(screen.getByRole('button', { name: '保存作品版本' }))
  await screen.findByRole('alert')
  const writes = m.request.mock.calls.filter(c => c[1]?.method === 'POST')
  expect(JSON.parse(writes.at(-1)![1].body)).toMatchObject({
    source_revision: 9,
    parent_version: 1,
    contribution: 'mixed',
  })
})
it('protects unsaved work before changing milestones', async () => {
  render(<InquiryWorkspace />)
  fireEvent.change(await screen.findByRole('textbox', { name: '作品正文' }), {
    target: { value: '草稿未存' },
  })
  fireEvent.click(screen.getByRole('button', { name: /2检验改进/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('草稿尚未保存')
  expect(m.request.mock.calls.filter(c => c[1]?.method === 'POST')).toHaveLength(0)
})
it('records an exact artifact activity before opening teach AI', async () => {
  render(<InquiryWorkspace />)
  await screen.findByRole('textbox', { name: '作品正文' })
  fireEvent.click(screen.getByRole('button', { name: '我教AI答辩' }))
  await waitFor(() => expect(m.push).toHaveBeenCalled())
  const call = m.request.mock.calls.find(c => c[0].endsWith('/activity'))!
  expect(JSON.parse(call[1].body)).toMatchObject({
    task_id: 'task',
    artifact_version: 1,
    kind: 'teach_ai',
    objective_id: 'k',
  })
  expect(m.push.mock.calls[0][0]).toContain('inquiry_id=task&artifact_version=1')
})
it('fences late data after changing projects', async () => {
  let resolve!: (v: unknown) => void
  m.request.mockImplementation((path: string) =>
    path.endsWith('/jobs')
      ? Promise.resolve([])
      : path.includes('/p/')
        ? new Promise(done => {
            resolve = done
          })
        : Promise.resolve({ ...initial, project_id: 'other', task: null, tasks: [] })
  )
  const root = render(<InquiryWorkspace />)
  m.pathId = 'other'
  root.rerender(<InquiryWorkspace />)
  await screen.findByRole('button', { name: '自己制定任务' })
  await act(async () => resolve(initial))
  expect(screen.queryByDisplayValue('保存的初稿')).toBeNull()
})
it('allows multiline constraints with a trailing newline', () => {
  const save = vi.fn()
  render(
    <InquiryContractEditor
      initial={spec}
      objectives={[]}
      busy={false}
      tr={zh => zh}
      onSave={save}
      onCancel={() => {}}
    />
  )
  fireEvent.click(screen.getByText('约束与时间（可选）'))
  const field = screen.getByRole('textbox', { name: '约束条件，每行一项' })
  fireEvent.change(field, { target: { value: '预算清楚\n' } })
  expect(field).toHaveValue('预算清楚\n')
  fireEvent.change(field, { target: { value: '预算清楚\n来源可查' } })
  fireEvent.click(screen.getByRole('button', { name: '确认并开始任务' }))
  expect(save.mock.calls[0][0].constraints).toEqual(['预算清楚', '来源可查'])
})
