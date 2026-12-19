import { parseFragment, type DefaultTreeAdapterTypes } from 'parse5'
import { createElement, Fragment, memo, type ReactNode } from 'react'

type Node = DefaultTreeAdapterTypes.ChildNode
const tags = new Set([
  'p', 'sup', 'sub', 'u', 'b', 'i', 'em', 'strong',
  'math', 'mrow', 'mi', 'mn', 'mo', 'mtext', 'mfrac', 'msub', 'msup', 'msubsup',
  'msqrt', 'mroot', 'mover', 'munder', 'munderover', 'mtable', 'mtr', 'mtd',
])
const skip = new Set(['script', 'style', 'iframe', 'svg', 'object', 'template', 'annotation', 'annotation-xml'])

// The legacy export lost the first opening quote and left a quote after the last tag.
// Repair only attribute delimiters, never backslashes in the mathematical text.
function normalize(text: string) {
  const source = text.trim()
  if (!source.startsWith('<') || !source.includes('\\"')) return source
  return source.replace(/>"$/, '>').replace(/<[a-z][^>]*>/gi, tag =>
    tag.replace(/=\\(?=[^"\\\s>])/, '="').replace(/\\"/g, '"')
  )
}

// Parse off-DOM and rebuild only supported elements. No source URLs, styles or handlers.
function renderNode(node: Node, key: number, depth = 0): ReactNode {
  if (node.nodeName === '#text' && 'value' in node) return node.value
  if (!('tagName' in node) || skip.has(node.tagName) || depth > 64) return null
  const tag = node.tagName
  const attr = (name: string) => node.attrs.find(a => a.name === name)?.value
  if (tag === 'br') return <br key={key} />
  if (tag === 'img') {
    const alt = attr('alt')?.trim()
    return <span key={key} className="inline-block rounded bg-muted px-2 text-xs text-muted-foreground">
      {alt ? '原图未收录 · ' + alt : '原卷配图未收录'}
    </span>
  }
  const children = node.childNodes.map((child, i) => renderNode(child, i, depth + 1))
  // Browsers implement MathML Core, which omits the old mfenced shorthand.
  if (tag === 'mfenced') {
    const separators = (attr('separators') ?? ',').replace(/\s/g, '')
    const items = children.filter(c => c != null && !(typeof c === 'string' && !c.trim()))
    return createElement('mrow', { key },
      createElement('mo', null, attr('open') ?? '('),
      items.map((item, i) => <Fragment key={i}>
        {i > 0 && separators && createElement('mo', null, separators[Math.min(i - 1, separators.length - 1)])}
        {item}
      </Fragment>),
      createElement('mo', null, attr('close') ?? ')')
    )
  }
  if (tag === 'mstyle') return createElement('mrow', { key }, children)
  if (!tags.has(tag)) return <Fragment key={key}>{children}</Fragment>
  const normal = tag === 'mi' && attr('mathvariant') === 'normal'
  return createElement(tag, normal ? { key, mathvariant: 'normal' } : { key }, children)
}

export const ExamQuestion = memo(function ExamQuestion({ text }: { text: string }) {
  if (!text?.trim()) return <p>原卷未记录题干</p>
  const nodes = parseFragment(normalize(text)).childNodes
  return (
    <div className="my-3 space-y-2 overflow-x-auto rounded-xl bg-muted/40 p-4 leading-7 break-words whitespace-pre-wrap [&_math]:text-[1.15em] [&_math]:[math-style:normal]">
      {nodes.map((node, i) => renderNode(node, i))}
    </div>
  )
})
