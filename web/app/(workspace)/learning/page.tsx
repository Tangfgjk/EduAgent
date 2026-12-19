'use client'

import { useCapabilityAccess } from '@/components/access/CapabilityAccessContext'
import { HistoryStart } from '@/components/learning/MathPractice'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import UnifiedLearningHome from '@/components/learning/UnifiedLearningHome'

export default function LearningPage() {
  const { loading, has } = useCapabilityAccess()
  if (loading) return <div className="p-6" aria-busy="true">正在加载学习记录…</div>
  return has('llm') ? <UnifiedLearningHome /> : <LearningArchive />
}

function LearningArchive() {
  const { loading, learningPolicy, userId } = useAuthStatus()
  const canRead = !learningPolicy || learningPolicy.allowedSurfaces.includes('chat')
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-4xl space-y-6 px-4 pb-8 sm:px-8">
        {!loading && canRead && <HistoryStart key={userId} />}
        <section className="rounded-2xl border border-border bg-card p-5">
          <h2 className="font-semibold">开始津津陪学</h2>
          <p className="my-3 text-sm text-muted-foreground">
            新建学习项目和使用陪学需要配置自己的模型。查看已有的数学诊断无需 API Key。
          </p>
          <a href="/settings/personal-models" className="inline-block rounded-xl bg-primary px-4 py-2 text-sm text-primary-foreground">配置我的模型</a>
        </section>
      </div>
    </div>
  )
}
