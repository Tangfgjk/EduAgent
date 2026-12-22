// Run with a dedicated, authorized account. Input is JSON on stdin, never argv.
// No screenshots, storage state, student text, credentials or IDs are written.
const { chromium } = require('playwright')
const { readFileSync } = require('node:fs')
const assert = require('node:assert/strict')
const origin = 'http://127.0.0.1:3782'
let step = 'startup'

async function verify() {
  const { username, password, project, history = true } = JSON.parse(readFileSync(0, 'utf8'))
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  try {
    const ctx = await browser.newContext({ locale: 'zh-CN', serviceWorkers: 'block' })
    await ctx.route('**/*', route => {
      const req = route.request()
      const url = new URL(req.url())
      if (url.origin !== origin) return route.abort()
      if (!['GET', 'HEAD'].includes(req.method()) && url.pathname !== '/api/auth/login')
        return route.abort()
      return route.continue()
    })
    const page = await ctx.newPage()
    const report = {}
    page.setDefaultTimeout(20000)
    const open = path => page.goto(origin + path, { waitUntil: 'domcontentloaded' })
    const click = name => page.getByRole('button', { name, exact: true }).click()
    const see = text => page.getByText(text).first().waitFor({ state: 'visible' })
    step = 'login'
    await open('/login')
    await page.locator('#username').fill(username)
    await page.locator('#password').fill(password)
    const login = page.waitForResponse(r => new URL(r.url()).pathname === '/api/auth/login')
    await page.locator('button[type=submit]').click()
    const response = await login
    assert.equal(response.status(), 200)
    assert.ok(!(await response.json()).must_change_password)
    await page.waitForURL(u => !u.pathname.startsWith('/login'))
    report.authenticated = true
    step = 'learning'
    await open('/learning?wj_workspace=')
    await see('创建学习项目')
    const index = await ctx.request.get(origin + '/api/mastery-paths/topics/index?wj_workspace=')
    assert.equal(index.status(), 200)
    const { topics } = await index.json()
    report.projects = topics.length
    if (history) {
      step = 'math history'
      const summary = page.locator('summary').filter({ hasText: '历史数学诊断' }).first()
      await summary.waitFor()
      if (!(await summary.evaluate(el => el.parentElement.open))) await summary.click()
      await see('查看历次考试和原始作答')
      await page.getByText('查看历次考试和原始作答').first().click()
      await see(/试卷记录 #/)
      report.history = true
    }
    if (topics.length) {
      step = 'project'
      const id = project || topics[0].path_id
      assert.ok(topics.some(t => t.path_id === id))
      await open('/learning/projects/' + encodeURIComponent(id) + '?wj_workspace=')
      await page.getByRole('link', {name:'学习诊断', exact:true}).click()
      step = 'training'
      await click('个人模型训练')
      await see('按时间预分组')
      await page.getByRole('button', {name:'训练并更新诊断'}).waitFor()
      report.training = true
      for (const tab of ['证据溯源', '数据质量', '计划变化']) {
        step = tab
        await click(tab)
        assert.equal(await page.getByRole('button', {name:tab, exact:true}).getAttribute('aria-pressed'), 'true')
      }
      step = 'strategy'
      await page.getByRole('link', {name:'RSI 策略效果'}).click()
      await see('让教学方式随你的表现改进')
      report.strategy = true
    }
    console.log(JSON.stringify(report))
  } finally {
    await browser.close()
  }
}
verify().catch(error => {
  console.error('Verification failed at', step, error.name)
  process.exitCode = 1
})

