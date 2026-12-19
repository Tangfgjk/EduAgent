import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { ExamQuestion } from '@/components/learning/ExamQuestion'

test('preserves absolute value, square brackets, powers and comparison signs', () => {
  const { container } = render(<ExamQuestion text={'<p><math><mfenced open="|" close="|"><mi>x</mi></mfenced><mo>∈</mo><mfenced open="[" close="]"><mn>0</mn><mn>3</mn></mfenced></math></p><p>a<sup>2</sup>&lt;1</p>'} />)
  expect(container.textContent).toBe('|x|∈[0,3]a2<1')
  expect(container.querySelector('sup')?.textContent).toBe('2')
  expect(container.querySelector('mfenced')).toBeNull()
})

test('never mounts imported active content or loads original image URLs', () => {
  const { container } = render(<ExamQuestion text={'<p style="display:none" onclick="bad()">题干<img src="/quesbank/a.png" onerror="bad()"></p><script>bad()</script><math href="bad"><mi>x</mi></math><iframe src="bad"></iframe>'} />)
  expect(screen.getByText('原卷配图未收录')).toBeVisible()
  expect(container.querySelector('img,iframe,script,[onclick],[onerror],[style],[href],[src]')).toBeNull()
  expect(container.textContent).not.toContain('bad')
})

test('plain text still works', () => {
  render(<ExamQuestion text="若 1 < x 且 x > 0，求 x 的取值范围。" />)
  expect(screen.getByText('若 1 < x 且 x > 0，求 x 的取值范围。')).toBeVisible()
})
