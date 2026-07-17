// state/session.ts
// ==================
// MVP 阶段的跨页共享状态：当前选中的文档、最近一次提交的计分结果。
// 三页 MVP 范围小，不引入 Pinia——一个模块级 ref 就够，页面间靠这个
// 传递"刚提交的计分结果"（ScoreResult 结构嵌套，不适合塞进路由 query）。

import { ref } from 'vue'
import { listDocuments } from '../api/client'
import type { Answers, ScoreResult } from '../api/types'

export const currentDocumentId = ref<string>('')
export const lastAnswers = ref<Answers>({})
export const lastScoreResult = ref<ScoreResult | null>(null)

// 顶部文档下拉框的选项列表。抽到这里（而不是留在 App.vue 局部状态里）
// 是因为"导入 MinerU 结果"页跑完一个新文档后，需要让顶部下拉框立刻看到
// 这个新 document_id，两个组件必须共享同一份列表才行。
export const documentIds = ref<string[]>([])

export async function refreshDocumentIds(): Promise<string[]> {
  const res = await listDocuments()
  documentIds.value = res.document_ids
  return res.document_ids
}
