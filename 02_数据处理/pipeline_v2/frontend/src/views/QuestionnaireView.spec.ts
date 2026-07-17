// 冒烟测试：只验证问卷页在拿到后端数据后能正常渲染、不抛异常。
import { describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import QuestionnaireView from './QuestionnaireView.vue'
import { currentDocumentId } from '../state/session'
import type { SmeQuestionnaire } from '../api/types'

// vi.mock 工厂会被提升到文件顶部，必须用 vi.hoisted 声明的变量，
// 不能直接引用下面模块作用域里的 const（否则会踩"提升后先于初始化访问"的坑）。
const { fixture, getQuestionnaireMock } = vi.hoisted(() => ({
  getQuestionnaireMock: vi.fn(),
  fixture: {
    meta: { document_id: 'SME_2024' },
    section_1_operations: {
      title: '业务场景题',
      scoring_note: '按等级作答',
      section_a: {
        title: '数字化基础场景',
        scenarios: [
          {
            scenario: '是否具备统一数据采集能力',
            constraint: true,
            levels: { 一级: '初步具备', 二级: '基本具备' },
            _debug: { question_id: 'Q_SCN_1', merge_group: 'g1' },
          },
        ],
      },
    },
    section_2_foundation: {
      title: '基础计分题',
      scoring_note: '按权重计分',
      items: [
        {
          id: 'Q01',
          indicator_path: '数字化基础/数据采集',
          weight: '20%',
          type: 'single_choice',
          question: '是否建立数据采集制度？',
          options: ['未建立', '部分建立', '已建立'],
        },
      ],
    },
  } satisfies SmeQuestionnaire,
}))

getQuestionnaireMock.mockResolvedValue(fixture)

vi.mock('../api/client', () => ({
  ApiError: class ApiError extends Error {},
  getQuestionnaire: getQuestionnaireMock,
  submitScore: vi.fn(),
}))

describe('QuestionnaireView', () => {
  it('renders without throwing once the questionnaire loads', async () => {
    currentDocumentId.value = 'SME_2024'
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: QuestionnaireView }],
    })

    const wrapper = mount(QuestionnaireView, {
      global: { plugins: [router] },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('问卷作答')
    expect(wrapper.text()).toContain('是否具备统一数据采集能力')
    expect(wrapper.text()).toContain('是否建立数据采集制度？')
    expect(wrapper.find('.error-text').exists()).toBe(false)
  })

  it('shows a friendly message instead of crashing when the questionnaire is not SME-shaped', async () => {
    // 反例：诊断类文档走的是 sections/groups/questions 通用渲染格式，
    // 没有 section_1_operations/section_2_foundation——之前这里会让
    // Object.entries(undefined) 抛出原始 TypeError，用户看到的是一句
    // 完全看不懂的报错。
    getQuestionnaireMock.mockResolvedValueOnce({
      meta: { document_id: 'GBT36073_2025' },
      sections: [{ section_id: 'S001', title: '数据战略', groups: [] }],
    })

    currentDocumentId.value = 'GBT36073_2025'
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: QuestionnaireView }],
    })

    const wrapper = mount(QuestionnaireView, {
      global: { plugins: [router] },
    })
    await flushPromises()

    expect(wrapper.text()).not.toContain('TypeError')
    expect(wrapper.find('.error-text').text()).toContain('SME_2024')
  })
})
