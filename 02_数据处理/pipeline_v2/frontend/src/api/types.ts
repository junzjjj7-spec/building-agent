// api/types.ts
// ==============
// 后端返回结构的最小类型定义。canonical model 本身因 section_type
// 不同而结构各异（weighted_indicator_tree / scenario_matrix /
// grading_rule_table ...），MVP 阶段用通用 JSON 树编辑器展示，不针对
// 每种语义类型做强类型/定制表单，所以这里用 unknown 而非精确建模。

// POST /documents/process 的请求体——flat_json_path/raw_json_path 是
// MinerU 已经跑完之后产出的两个 JSON 在服务器本地文件系统上的路径，
// 不是浏览器端的文件上传（这个 API 本来就不接受 PDF，MinerU 本身也不在
// 这个代码库里被调用，一直是外部手工跑）。
export interface ProcessDocumentRequest {
  document_id: string
  flat_json_path: string
  raw_json_path: string
}

export interface JobAccepted {
  job_id: string
  status: string
}

// 跟后端 api/jobs.py 的 JobRecord.status 字段值保持一致。
export type JobStatus = 'queued' | 'running' | 'completed' | 'failed'

export interface JobStatusResponse {
  job_id: string
  status: JobStatus
  result: Record<string, unknown> | null
  error: string | null
}

export interface RebuildResult {
  success: boolean
  artifact_paths: string[]
  validation_errors: string[]
  validation_warnings: string[]
  rebuilt_stages: string[]
}

// section_2_foundation 里的一道权重计分题（single_choice / multi_choice）
export interface FoundationQuestionnaireItem {
  id: string
  indicator_path: string
  weight: string
  type: 'single_choice' | 'multi_choice' | string
  question: string
  options: string[]
  source_ref?: Record<string, unknown>
}

// section_1_operations 里某个业务场景的等级题（scenario）
export interface ScenarioQuestionnaireItem {
  scenario: string
  constraint: boolean
  levels: Record<string, string> // { "一级": "...", "二级": "...", ... }
  _debug?: {
    question_id: string
    merge_group: string
    [key: string]: unknown
  }
}

export interface OperationsSectionGroup {
  title: string
  scenarios: ScenarioQuestionnaireItem[]
}

// MVP 只支持 SME 这种"双段式"渲染格式（normative，唯一有
// publishable=true 评分数据的文档）——通用渲染器格式（sections 数组 +
// groups + 选项对象）的 5 份 diagnostic 文档暂不接入前端，见
// memory/project_frontend_backend_core_progress.md。
export interface SmeQuestionnaire {
  meta: {
    document_id: string
    title?: string
    [key: string]: unknown
  }
  section_1_operations: {
    title: string
    scoring_note?: string
    [sectionId: string]: OperationsSectionGroup | string | undefined
  }
  section_2_foundation: {
    title: string
    scoring_note?: string
    items: FoundationQuestionnaireItem[]
  }
}

export interface GradingRuleEvaluation {
  level: number
  level_label: string
  satisfied: boolean
  foundation_score_min: number
  scenario_count: number
  min_scenarios: number
  constraint_scenario_count: number
  min_constraint_scenarios: number
}

export interface ScoreResult {
  success: boolean
  mode: 'normative' | 'diagnostic' | string
  validation_errors: string[]
  foundation_score: number | null
  foundation_max: number | null
  question_scores: Record<string, number>
  scenario_answers: Record<string, number>
  scenario_level_counts: Record<string, number>
  scenario_constraint_level_counts: Record<string, number>
  achieved_level: number | null
  achieved_level_label: string | null
  grading_rule_evaluations: GradingRuleEvaluation[]
}

// 前端本地状态：用户对 section_2_foundation 每题的作答。
// single_choice -> number（选项序号）；multi_choice -> number[]。
export type FoundationAnswer = number | number[] | string

export interface Answers {
  // 场景题：question_id -> 等级（0~level_count）
  [questionId: string]: FoundationAnswer
}
