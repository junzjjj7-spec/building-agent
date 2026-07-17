// 冒烟测试：验证计分结果页在"无结果"和"normative 有结果"两种状态下
// 都能正常渲染、不抛异常，不测交互细节。
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ScoreReportView from './ScoreReportView.vue'
import { lastScoreResult } from '../state/session'

describe('ScoreReportView', () => {
  it('renders the empty-state hint when there is no score result yet', () => {
    lastScoreResult.value = null
    const wrapper = mount(ScoreReportView)

    expect(wrapper.text()).toContain('还没有计分结果')
  })

  it('renders the score summary without throwing when a normative result exists', () => {
    lastScoreResult.value = {
      success: true,
      mode: 'normative',
      validation_errors: [],
      foundation_score: 82,
      foundation_max: 100,
      question_scores: { Q01: 1 },
      scenario_answers: { Q_SCN_1: 2 },
      scenario_level_counts: { 一级: 1, 二级: 1 },
      scenario_constraint_level_counts: { 一级: 1 },
      achieved_level: 2,
      achieved_level_label: '二级',
      grading_rule_evaluations: [
        {
          level: 2,
          level_label: '二级',
          satisfied: true,
          foundation_score_min: 60,
          scenario_count: 2,
          min_scenarios: 1,
          constraint_scenario_count: 1,
          min_constraint_scenarios: 1,
        },
      ],
    }

    const wrapper = mount(ScoreReportView)

    expect(wrapper.text()).toContain('计分结果')
    expect(wrapper.text()).toContain('82')
    expect(wrapper.text()).toContain('二级')
  })
})
