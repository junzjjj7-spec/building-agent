// 冒烟测试：验证导入页在提交后走完 queued -> running -> completed 的轮询
// 状态机不抛异常，且成功后会跳转到 canonical 页——不测真实网络细节。
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import ImportDocumentView from './ImportDocumentView.vue'
import { currentDocumentId } from '../state/session'

const { processDocument, getJobStatus, listDocuments } = vi.hoisted(() => ({
  processDocument: vi.fn(),
  getJobStatus: vi.fn(),
  listDocuments: vi.fn().mockResolvedValue({ document_ids: ['NEW_DOC'] }),
}))

vi.mock('../api/client', () => ({
  ApiError: class ApiError extends Error {},
  processDocument,
  getJobStatus,
  listDocuments,
}))

beforeEach(() => {
  vi.useFakeTimers()
  processDocument.mockReset()
  getJobStatus.mockReset()
})

afterEach(() => {
  vi.useRealTimers()
})

async function mountView() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: ImportDocumentView },
      { path: '/canonical', name: 'canonical', component: { template: '<div>canonical</div>' } },
    ],
  })
  const wrapper = mount(ImportDocumentView, { global: { plugins: [router] } })
  return { wrapper, router }
}

describe('ImportDocumentView', () => {
  it('renders the form without throwing', async () => {
    const { wrapper } = await mountView()
    expect(wrapper.text()).toContain('导入 MinerU 解析结果')
    expect(wrapper.find('.error-text').exists()).toBe(false)
  })

  it('polls job status until completed, then navigates to /canonical', async () => {
    processDocument.mockResolvedValue({ job_id: 'job-1', status: 'queued' })
    getJobStatus
      .mockResolvedValueOnce({ job_id: 'job-1', status: 'running', result: null, error: null })
      .mockResolvedValueOnce({ job_id: 'job-1', status: 'completed', result: {}, error: null })

    const { wrapper, router } = await mountView()

    await wrapper.find('input[placeholder*="GBT36073"]').setValue('NEW_DOC')
    await wrapper.find('input[placeholder*="flattened_tables"]').setValue('/tmp/flat.json')
    await wrapper.find('input[placeholder*="content_list"]').setValue('/tmp/raw.json')
    await wrapper.find('form').trigger('submit.prevent')
    await flushPromises()

    expect(wrapper.text()).toContain('queued')

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()
    expect(wrapper.text()).toContain('running')

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(currentDocumentId.value).toBe('NEW_DOC')
    expect(router.currentRoute.value.path).toBe('/canonical')
  })

  it('shows the job error and stops polling when the job fails', async () => {
    processDocument.mockResolvedValue({ job_id: 'job-2', status: 'queued' })
    getJobStatus.mockResolvedValueOnce({
      job_id: 'job-2',
      status: 'failed',
      result: null,
      error: 'flat_json_path 不存在',
    })

    const { wrapper } = await mountView()
    await wrapper.find('input[placeholder*="GBT36073"]').setValue('BAD_DOC')
    await wrapper.find('input[placeholder*="flattened_tables"]').setValue('/no/such/file.json')
    await wrapper.find('input[placeholder*="content_list"]').setValue('/no/such/raw.json')
    await wrapper.find('form').trigger('submit.prevent')
    await flushPromises()

    await vi.advanceTimersByTimeAsync(1500)
    await flushPromises()

    expect(wrapper.text()).toContain('flat_json_path 不存在')
  })
})
