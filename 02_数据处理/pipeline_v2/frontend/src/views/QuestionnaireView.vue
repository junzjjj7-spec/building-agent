<script setup lang="ts">
// views/QuestionnaireView.vue
// ==============================
// MVP 只渲染 SME 的双段式问卷（section_1_operations 场景题 +
// section_2_foundation 权重计分题）——这是全项目唯一 publishable=true
// 的 normative 文档，其余 5 份 diagnostic 文档走的是完全不同的
// sections/groups/questions 通用渲染器结构，暂不接入前端（见
// memory: project_frontend_backend_core_progress）。

import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, getQuestionnaire, submitScore } from '../api/client'
import type { OperationsSectionGroup, SmeQuestionnaire } from '../api/types'
import { currentDocumentId, lastAnswers, lastScoreResult } from '../state/session'

const router = useRouter()

const questionnaire = ref<SmeQuestionnaire | null>(null)
const loading = ref(false)
const loadError = ref('')
const submitting = ref(false)
const submitError = ref('')

// question_id -> 作答（scenario: number 等级；single_choice: number 序号；
// multi_choice: number[] 序号数组）
const answers = reactive<Record<string, number | number[] | string>>({})

const CHINESE_NUMERALS: Record<string, number> = {
  一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10,
}

function levelLabelToNumber(label: string): number {
  const match = label.match(/([一二三四五六七八九十]|\d+)\s*级/)
  if (!match) return 0
  const token = match[1]
  if (/^\d+$/.test(token)) return Number(token)
  return CHINESE_NUMERALS[token] ?? 0
}

const operationsGroups = computed(() => {
  if (!questionnaire.value) return []
  const ops = questionnaire.value.section_1_operations
  return Object.entries(ops)
    .filter(([key, value]) => key !== 'title' && key !== 'scoring_note' && typeof value === 'object')
    .map(([sectionId, group]) => ({ sectionId, group: group as OperationsSectionGroup }))
})

async function load(documentId: string) {
  if (!documentId) return
  loading.value = true
  loadError.value = ''
  questionnaire.value = null
  Object.keys(answers).forEach((k) => delete answers[k])
  try {
    const data = await getQuestionnaire(documentId)
    // MVP 只认 SME_2024 的双段式问卷格式；其余诊断类文档走的是完全不同
    // 的 sections/groups/questions 通用渲染格式，暂不接入前端（见文件
    // 头部注释）。不做这层判断的话，下面 operationsGroups 直接对
    // undefined 的 section_1_operations 做 Object.entries()，会抛出
    // 让用户摸不着头脑的原始 TypeError（真实浏览器测试撞到过）。
    if (!data.section_1_operations || !data.section_2_foundation) {
      loadError.value =
        '当前文档的问卷格式暂不支持展示——前端目前只认 SME_2024 这种' +
        '双段式问卷，其余诊断类文档走的是不同的通用渲染格式，尚未接入。' +
        '请切换到 SME_2024。'
      return
    }
    questionnaire.value = data
    // 默认答案：场景题默认 0（未达标），基础题默认选第一个选项/不勾选，
    // 保证用户不用逐题都点一遍也能先看到一个试算结果。
    for (const { group } of operationsGroups.value) {
      for (const scenario of group.scenarios) {
        const qid = scenario._debug?.question_id
        if (qid) answers[qid] = 0
      }
    }
    for (const item of questionnaire.value.section_2_foundation.items) {
      if (item.type === 'multi_choice') answers[item.id] = []
      else if (item.type === 'essay') answers[item.id] = ''
      else answers[item.id] = 0
    }
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.message : String(e)
  } finally {
    loading.value = false
  }
}

watch(currentDocumentId, (id) => load(id), { immediate: true })

function levelOptions(levels: Record<string, string>): { number: number; label: string; text: string }[] {
  return Object.entries(levels)
    .map(([label, text]) => ({ number: levelLabelToNumber(label), label, text }))
    .sort((a, b) => a.number - b.number)
}

function toggleMultiChoice(questionId: string, index: number) {
  const current = (answers[questionId] as number[]) ?? []
  const pos = current.indexOf(index)
  if (pos >= 0) {
    current.splice(pos, 1)
  } else {
    current.push(index)
  }
  answers[questionId] = current
}

async function submit() {
  if (!currentDocumentId.value) return
  submitting.value = true
  submitError.value = ''
  try {
    const result = await submitScore(currentDocumentId.value, { ...answers })
    lastAnswers.value = { ...answers }
    lastScoreResult.value = result
    router.push('/score')
  } catch (e) {
    submitError.value = e instanceof ApiError ? e.message : String(e)
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page">
    <h2>2. 问卷作答</h2>

    <p v-if="!currentDocumentId" class="empty-hint">请先在顶部选择一个文档。</p>
    <p v-else-if="loading">加载中…</p>
    <p v-else-if="loadError" class="error-text">加载失败：{{ loadError }}</p>

    <template v-else-if="questionnaire">
      <section class="section-block">
        <h3>{{ questionnaire.section_1_operations.title }}</h3>
        <p class="hint">{{ questionnaire.section_1_operations.scoring_note }}</p>

        <div v-for="{ sectionId, group } in operationsGroups" :key="sectionId" class="group-block">
          <h4>{{ group.title }}</h4>
          <div v-for="scenario in group.scenarios" :key="scenario._debug?.question_id" class="scenario-card">
            <div class="scenario-title">
              <strong>{{ scenario.constraint || scenario.scenario }}</strong>
              <span v-if="scenario.scenario && scenario.constraint" class="constraint-badge">{{ scenario.scenario }}</span>
            </div>
            <div class="level-options">
              <label class="level-option">
                <input
                  type="radio"
                  :name="scenario._debug?.question_id"
                  :checked="answers[scenario._debug?.question_id ?? ''] === 0"
                  @change="answers[scenario._debug!.question_id] = 0"
                />
                未达到任何等级
              </label>
              <label
                v-for="opt in levelOptions(scenario.levels)"
                :key="opt.label"
                class="level-option"
              >
                <input
                  type="radio"
                  :name="scenario._debug?.question_id"
                  :checked="answers[scenario._debug?.question_id ?? ''] === opt.number"
                  @change="answers[scenario._debug!.question_id] = opt.number"
                />
                <strong>{{ opt.label }}</strong>：{{ opt.text }}
              </label>
            </div>
          </div>
        </div>
      </section>

      <section class="section-block">
        <h3>{{ questionnaire.section_2_foundation.title }}</h3>
        <p class="hint">{{ questionnaire.section_2_foundation.scoring_note }}</p>

        <div v-for="item in questionnaire.section_2_foundation.items" :key="item.id" class="foundation-card">
          <div class="foundation-title">
            {{ item.id }}. {{ item.question }}
            <span class="weight-badge">{{ item.weight }}</span>
          </div>
          <div class="options-list">
            <template v-if="item.type === 'multi_choice'">
              <label v-for="(opt, idx) in item.options" :key="idx" class="option-row">
                <input
                  type="checkbox"
                  :checked="((answers[item.id] as number[]) ?? []).includes(idx)"
                  @change="toggleMultiChoice(item.id, idx)"
                />
                {{ opt }}
              </label>
            </template>
            <template v-else-if="item.type === 'essay'">
              <textarea
                :value="(answers[item.id] as string)"
                @input="answers[item.id] = ($event.target as HTMLTextAreaElement).value"
                rows="4"
                class="essay-input"
                :placeholder="item.options?.[0] || '请输入您的回答...'"
              ></textarea>
            </template>
            <template v-else>
              <label v-for="(opt, idx) in item.options" :key="idx" class="option-row">
                <input
                  type="radio"
                  :name="item.id"
                  :checked="answers[item.id] === idx"
                  @change="answers[item.id] = idx"
                />
                {{ opt }}
              </label>
            </template>
          </div>
        </div>
      </section>

      <div class="actions">
        <button :disabled="submitting" @click="submit">
          {{ submitting ? '提交中…' : '提交并计分' }}
        </button>
      </div>
      <p v-if="submitError" class="error-text">提交失败：{{ submitError }}</p>
    </template>
  </div>
</template>

<style scoped>
.page {
  max-width: 900px;
}

.hint {
  color: var(--text-muted);
  margin-bottom: 12px;
}

.empty-hint,
.error-text {
  color: var(--text-muted);
}
.error-text {
  color: var(--danger);
}

.section-block {
  margin-bottom: 32px;
}

.group-block {
  margin-bottom: 16px;
}

.scenario-card,
.foundation-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 12px 16px;
  margin-bottom: 10px;
}

.scenario-title,
.foundation-title {
  font-weight: 600;
  margin-bottom: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
}

.constraint-badge {
  font-size: 11px;
  font-weight: 500;
  background: #fef3c7;
  color: #92400e;
  padding: 1px 6px;
  border-radius: 4px;
}

.weight-badge {
  font-size: 11px;
  font-weight: 500;
  color: var(--text-muted);
  margin-left: auto;
}

.level-options,
.options-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.level-option,
.option-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 13px;
  cursor: pointer;
}

.level-option input,
.option-row input {
  margin-top: 3px;
}

.actions {
  margin: 20px 0;
}

.actions button {
  padding: 10px 24px;
  background: var(--accent);
  color: #fff;
  border: none;
  border-radius: 6px;
  font-size: 14px;
}

.actions button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.essay-input {
  width: 100%;
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  font-family: inherit;
  background: var(--surface-2);
  color: var(--text);
  resize: vertical;
}
.essay-input:focus { outline: 2px solid var(--accent-soft); border-color: var(--accent); }
</style>
