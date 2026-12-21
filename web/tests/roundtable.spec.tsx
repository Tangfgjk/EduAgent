import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import Roundtable from '@/components/learning/Roundtable'

const m = vi.hoisted(() => ({
  request: vi.fn(),
  push: vi.fn(),
  query: '',
  prompt: vi.fn(),
  stream: vi.fn(() => () => {}),
}))

vi.mock('next/navigation', () => ({
  useParams: () => ({ pathId: 'p' }),
  useRouter: () => ({ push: m.push }),
  useSearchParams: () => new URLSearchParams(m.query),
}))
vi.mock('@/components/learning/LearningShell', () => ({
  LearningShell: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
}))
vi.mock('@/components/common/MarkdownRenderer', () => ({
  default: ({ content }: { content: string }) => <p>{content}</p>,
}))
vi.mock('@/lib/learning-project-api', () => ({
  projectRequest: m.request,
  projectEndpoint: (id: string) => '/topics/' + id,
  learningProjectRoute: (id: string) => '/learning/projects/' + id,
}))
vi.mock('@/lib/pending-prompt', () => ({ setPendingPrompt: m.prompt }))
vi.mock('@/lib/visible-event-stream', () => ({ startVisibleEventStream: m.stream }))

const project = {
  topic: {
    map: {
      modules: [
        {
          id: 'm1',
          name: '二次函数',
          knowledge_points: [{ id: 'kp1', name: '二次函数定义' }],
        },
      ],
    },
  },
}

const baseSession = {
  id: 'rt1',
  project: 'p',
  objective_id: 'kp1',
  objective_name: '二次函数定义',
  topic_question: 'a=0 时函数是否仍具备二次函数特征？',
  enabled_seats: ['example', 'skeptic', 'boundary'],
  moderator: {
    id: 'jinjin',
    name: '津津',
    stance: '主持与收束',
    description: '提炼争议焦点并汇总每轮共识与分歧。',
  },
  seats: [
    { id: 'example', name: '举例应用派', stance: '举例应用', description: '用具体例子检验观点' },
    { id: 'skeptic', name: '质疑反例派', stance: '质疑反例', description: '追问隐含前提与漏洞' },
    { id: 'boundary', name: '方法边界派', stance: '方法边界', description: '比较适用条件与边界' },
  ],
  state: 'awaiting_student',
  round: 1,
  active_step: null,
  ai_turn_count: 2,
  human_turn_count: 0,
  messages: [
    {
      id: 'm0',
      role: 'moderator',
      seat: 'jinjin',
      seat_name: '津津',
      stance: '主持与收束',
      round: 1,
      text: 'a=0 时函数是否仍具备二次函数特征？',
      at: 1000,
    },
    {
      id: 'm1',
      role: 'seat',
      seat: 'example',
      seat_name: '举例应用派',
      stance: '举例应用',
      stance_point: '代入 a=0 退化为直线',
      round: 1,
      text: 'y = 0*x^2 + 2x + 1 是一条直线。',
      source_ids: ['S1'],
      at: 1001,
    },
    {
      id: 'rev1',
      role: 'review',
      seat: 'jinjin',
      seat_name: '津津 · 独立核查',
      round: 1,
      text: '本轮已完成初步辨析。',
      corrections: [
        {
          target_message_id: 'm1',
          issue: '未说明次数定义',
          clarification: '函数次数由最高非零项决定。',
        },
      ],
      focal_disagreements: ['形式写法与代数次数的区别'],
      next_question: '如果 b=0 但 a!=0 呢？',
      at: 1002,
    },
  ],
  round_reviews: [
    {
      id: 'rev1',
      round: 1,
      corrections: [],
      focal_disagreements: ['形式写法与代数次数的区别'],
      moderator_summary: '本轮已完成初步辨析。',
      next_question: '如果 b=0 但 a!=0 呢？',
      source_ids: ['S1'],
    },
  ],
  conclusion: null,
  sources: [{ id: 'S1', title: 'notes.md', excerpt: '二次函数要求 a != 0。' }],
  stale: false,
  disclaimer:
    '圆桌研讨用于多视角辨析，AI 席位发言为模拟立场；结论卡不等于独立掌握证据，也不会写入个人训练样本或教学策略评估。',
  created_at: 1000,
  updated_at: 1002,
}

function setupMock(
  session: unknown = baseSession,
  opts?: {
    catalogTasks?: unknown[]
    history?: unknown[]
    recommendation?: unknown
  }
) {
  m.request.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.endsWith('/project')) return project
    if (path.endsWith('/inquiry/catalog')) return { tasks: opts?.catalogTasks ?? [] }
    if (path.includes('/roundtables/recommend')) {
      return (
        opts?.recommendation ?? {
          objective_id: 'kp1',
          objective_name: '二次函数定义',
          objective_type: 'concept',
          recommended_seats: ['example', 'skeptic', 'boundary'],
          reason: '推荐三席从实例、反例与边界全面辨析。',
          diagnostic_summary: {
            missing_abilities: ['explanation'],
            attempts: 0,
            independent_successes: 0,
            assisted_successes: 0,
            recent_mistakes_count: 0,
            goal_achieved: false,
          },
        }
      )
    }
    if (path.endsWith('/tutor-handoff')) {
      return {
        roundtable_id: 'rt1',
        objective_name: '二次函数定义',
        conclusion_version: 1,
        unresolved_dissent: ['应先从图像还是代数次数理解定义'],
        open_questions: ['含参二次函数何时退化？'],
      }
    }
    if (path.endsWith('/start-check')) {
      return {
        pending: false,
        session_id: '',
        phase: 'initial',
        round_id: 'chk-1',
        prompt: '针对含参二次函数退化假设的全新独立核查题',
      }
    }
    if (path.endsWith('/roundtables') && !init?.method) return opts?.history ?? []
    return session
  })
}

beforeEach(() => {
  m.query = ''
  m.request.mockReset()
  m.push.mockReset()
  m.prompt.mockReset()
  m.stream.mockClear()
  Element.prototype.scrollIntoView = vi.fn()
})

test('setup uses read-only inquiry catalog, lets learner link an artifact, and enforces minimum 2 seats', async () => {
  setupMock(baseSession, {
    catalogTasks: [
      {
        id: 'inq-1',
        title: '二次函数实验报告',
        state: 'active',
        confirmed: true,
        latest_version: 1,
        artifact_count: 1,
        objective_ids: ['kp1'],
        artifacts: [
          {
            version: 1,
            milestone_id: 'ms1',
            milestone_title: '初稿探究',
            objective_ids: ['kp1'],
            contribution: 'mixed',
            linkable: true,
          },
        ],
      },
    ],
    history: [
      {
        id: 'rt-old',
        objective_id: 'kp1',
        objective_name: '二次函数定义',
        topic_question: '历史圆桌议题',
        enabled_seats: ['example', 'skeptic'],
        state: 'concluded',
        stale: true,
        round: 1,
        ai_turn_count: 2,
        human_turn_count: 1,
        has_conclusion: true,
        created_at: 1000,
        updated_at: 1010,
      },
    ],
  })
  render(<Roundtable />)

  // Must call read-only /inquiry/catalog and NEVER /inquiry
  const artifactSelect = await screen.findByRole('combobox', { name: '关联探究作品（可选）' })
  expect(m.request).toHaveBeenCalledWith('/topics/p/inquiry/catalog')
  expect(m.request).not.toHaveBeenCalledWith('/topics/p/inquiry')
  expect(screen.getByText('资料已更新')).toBeVisible()
  expect(await screen.findByText(/津津诊断推荐/)).toBeVisible()
  expect(screen.getByRole('button', { name: /迁移变式派/ })).toBeVisible()

  fireEvent.change(artifactSelect, { target: { value: 'inq-1:1' } })

  // Deselect boundary -> 2 seats remain; attempting to deselect skeptic shows hint and keeps 2 seats
  const boundaryBtn = screen.getByRole('button', { name: /方法边界派/ })
  const skepticBtn = screen.getByRole('button', { name: /质疑反例派/ })
  fireEvent.click(boundaryBtn)
  fireEvent.click(skepticBtn)
  expect(screen.getByText(/至少需保留 2 个辩论席位/)).toBeVisible()

  fireEvent.change(screen.getByRole('textbox', { name: '自拟争议议题（可选）' }), {
    target: { value: 'a=0 为什么不能算二次函数？' },
  })
  fireEvent.click(screen.getByRole('button', { name: '开启圆桌研讨' }))

  await waitFor(() =>
    expect(m.request).toHaveBeenCalledWith(
      '/topics/p/roundtables',
      expect.objectContaining({
        method: 'POST',
        body: expect.stringContaining('"inquiry_id":"inq-1"'),
      })
    )
  )
  const createCall = m.request.mock.calls.find(
    ([path, init]) => path === '/topics/p/roundtables' && init?.method === 'POST'
  )
  expect(createCall?.[1]?.body).toContain('"seats":["example","skeptic"]')
  expect(createCall?.[1]?.body).toContain('"artifact_version":1')
  expect(m.push).toHaveBeenCalledWith(expect.stringContaining('roundtable=rt1'))
})

test('blocks premature finish with single disabled button before first round review completes', async () => {
  m.query = 'roundtable=rt1'
  setupMock({
    ...baseSession,
    state: 'running',
    ai_turn_count: 1,
    completed_round_count: 0,
    can_finish: false,
    round_reviews: [],
    messages: baseSession.messages.slice(0, 2),
    active_step: { kind: 'seat', seat: 'skeptic', round: 1 },
  })
  render(<Roundtable />)

  const finishButtons = await screen.findAllByRole('button', { name: '结束并生成结论卡' })
  expect(finishButtons).toHaveLength(1)
  expect(finishButtons[0]).toBeDisabled()
})

test('supports @seat targeted interjection, reviewer correction notice, and live SSE subscription', async () => {
  m.query = 'roundtable=rt1'
  setupMock({
    ...baseSession,
    state: 'running',
    active_step: { kind: 'seat', seat: 'skeptic', round: 1 },
  })
  render(<Roundtable />)

  expect(await screen.findByText('核查纠正提示')).toBeVisible()
  expect(screen.getByText('发言中…')).toBeVisible()
  await waitFor(() => expect(m.stream).toHaveBeenCalled())

  // Target @质疑反例派 and submit interjection even while AI is running
  fireEvent.click(screen.getByRole('button', { name: '@质疑反例派' }))
  fireEvent.change(screen.getByRole('textbox', { name: '我的插话或观点' }), {
    target: { value: '请给一个具体的反例' },
  })
  fireEvent.click(screen.getByRole('button', { name: '随时插话 / 发送' }))

  await waitFor(() =>
    expect(m.request).toHaveBeenCalledWith(
      '/topics/p/roundtables/rt1/interject',
      expect.objectContaining({
        method: 'POST',
        body: expect.stringContaining('"target_seat":"skeptic"'),
      })
    )
  )
})

test('stale roundtable shows read-only warning banner and hides composer', async () => {
  m.query = 'roundtable=rt1'
  setupMock({ ...baseSession, state: 'stale', stale: true })
  render(<Roundtable />)

  expect(await screen.findByText(/项目资料或知识点已更新，本场圆桌已转为只读历史记录/)).toBeVisible()
  expect(screen.queryByRole('button', { name: '随时插话 / 发送' })).toBeNull()
})

test('conclusion card renders consensus, dissent, disclaimer, and handoff links', async () => {
  m.query = 'roundtable=rt1'
  setupMock({
    ...baseSession,
    state: 'concluded',
    human_turn_count: 1,
    messages: [
      ...baseSession.messages,
      { id: 'h1', role: 'human', text: '我认为必须保证 a != 0', round: 2, at: 1005 },
    ],
    conclusion: {
      summary: '多视角辨析确认了二次项系数非零的前提，但在引入方式上存在分歧。',
      consensus: [
        {
          point: 'a=0 时不再是二次函数',
          seat_stances: [{ seat: 'example', position: 'agree', reason: '图像退化为直线' }],
          human_turn_ids: ['h1'],
          source_ids: ['S1'],
        },
      ],
      dissent: [
        {
          point: '应先从图像还是代数次数理解定义',
          seat_stances: [{ seat: 'skeptic', position: 'reserve', reason: '图像易掩盖代数本质' }],
          human_turn_ids: ['h1'],
          source_ids: ['S1'],
        },
      ],
      cognitive_conflicts: [
        {
          claim_a: '含平方项即为二次函数',
          claim_b: '系数非零才决定函数次数',
          learner_position: '支持必须满足 a != 0',
          why_it_matters: '含参分类讨论的关键前提',
        },
      ],
      hypotheses_to_verify: [
        {
          hypothesis: '能在含参问题中主动讨论二次项系数归零',
          verification_focus: '给出含参变式函数判定任务',
          suggested_evidence_kind: 'transfer',
          source_ids: ['S1'],
        },
      ],
      open_questions: ['含参二次函数何时退化？'],
      human_turn_ids: ['h1'],
      source_ids: ['S1'],
      disclaimer: baseSession.disclaimer,
    },
  })
  render(<Roundtable />)

  expect(await screen.findByRole('region', { name: '圆桌结论卡' })).toBeVisible()
  expect(screen.getByText(/结论卡不等于独立掌握证据/)).toBeVisible()
  expect(screen.getByText('a=0 时不再是二次函数')).toBeVisible()
  expect(screen.getByText('应先从图像还是代数次数理解定义')).toBeVisible()
  expect(screen.getByText('核心认知冲突')).toBeVisible()
  expect(screen.getByText('能在含参问题中主动讨论二次项系数归零')).toBeVisible()
  expect(screen.getAllByRole('link', { name: '查看学生原话 1' })[0]).toHaveAttribute(
    'href',
    '#roundtable-turn-h1'
  )
  expect(screen.getByRole('link', { name: '进入独立核查' }).getAttribute('href')).toContain(
    '/checks?objective=kp1'
  )

  fireEvent.click(screen.getByRole('button', { name: '生成针对分歧的独立核查' }))
  await waitFor(() =>
    expect(m.request).toHaveBeenCalledWith(
      '/topics/p/roundtables/rt1/start-check',
      expect.objectContaining({ method: 'POST' })
    )
  )
  expect(m.prompt).toHaveBeenCalledWith(
    expect.stringContaining('独立核查题'),
    expect.anything()
  )

  fireEvent.click(screen.getByRole('button', { name: '带分歧去问津津' }))
  await waitFor(() =>
    expect(m.request).toHaveBeenCalledWith(
      '/topics/p/roundtables/rt1/tutor-handoff',
      expect.objectContaining({ method: 'POST' })
    )
  )
  expect(m.prompt).toHaveBeenCalledWith(
    expect.stringContaining('rt1'),
    expect.anything()
  )
  expect(m.push).toHaveBeenCalledWith(expect.stringContaining('/learning/mastery/p/sessions'))
})
