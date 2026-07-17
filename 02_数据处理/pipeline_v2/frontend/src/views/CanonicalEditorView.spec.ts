// 冒烟测试：只验证页面在拿到后端数据后能正常渲染、不抛异常，不测交互细节。
import { describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import CanonicalEditorView from './CanonicalEditorView.vue'
import { currentDocumentId } from '../state/session'

vi.mock('../api/client', () => ({
  ApiError: class ApiError extends Error {},
  getCanonicalModel: vi.fn().mockResolvedValue({
    document_id: 'SME_2024',
    extraction_quality: { source_table_count: 3 },
    sections: [
      {
        section_id: 'weighted_indicator_tree',
        section_type: 'weighted_indicator_tree',
        data: { primary_indicators: [] },
      },
      {
        section_id: 'scenario_matrix',
        section_type: 'scenario_matrix',
        data: { scenarios: [] },
      },
    ],
  }),
  rebuild: vi.fn(),
}))

describe('CanonicalEditorView', () => {
  it('renders without throwing once the canonical model loads', async () => {
    currentDocumentId.value = 'SME_2024'
    const wrapper = mount(CanonicalEditorView)
    await flushPromises()

    expect(wrapper.text()).toContain('Canonical 树查看')
    // weighted_indicator_tree 走 GraphEditor，其余走 JsonTreeEditor——两条
    // 分流路径都应该渲染成功而不抛异常。
    expect(wrapper.text()).toContain('加权指标树')
    expect(wrapper.find('.error-text').exists()).toBe(false)
  })
})
