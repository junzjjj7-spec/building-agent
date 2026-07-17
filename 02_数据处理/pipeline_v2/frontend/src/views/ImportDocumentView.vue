<script setup lang="ts">
// views/ImportDocumentView.vue
// ==============================
// "导入 MinerU 结果"页——不是 PDF 上传页。POST /documents/process 接收的
// flat_json_path/raw_json_path 是 MinerU 已经在服务器本地跑完之后产出的
// 两个 JSON 文件路径；这个 API 本来就不接受 PDF，MinerU 本身也从没被这个
// 代码库调用过（一直是外部手工跑）。文案必须如实反映这一点，不能叫
// "上传 PDF"，否则会让用户以为点一下就能把 MinerU 也跑了。

import { computed, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, getJobStatus, processDocument } from '../api/client'
import type { JobStatusResponse } from '../api/types'
import { currentDocumentId, refreshDocumentIds } from '../state/session'

const router = useRouter()

const documentId = ref('')
const flatJsonPath = ref('')
const rawJsonPath = ref('')

const submitting = ref(false)
const submitError = ref('')
const job = ref<JobStatusResponse | null>(null)

let pollTimer: ReturnType<typeof setInterval> | undefined

const polling = computed(
  () => job.value?.status === 'queued' || job.value?.status === 'running',
)

function stopPolling() {
  if (pollTimer !== undefined) {
    clearInterval(pollTimer)
    pollTimer = undefined
  }
}

onUnmounted(stopPolling)

async function submit() {
  if (!documentId.value || !flatJsonPath.value || !rawJsonPath.value) return
  submitting.value = true
  submitError.value = ''
  job.value = null
  stopPolling()

  try {
    const accepted = await processDocument({
      document_id: documentId.value,
      flat_json_path: flatJsonPath.value,
      raw_json_path: rawJsonPath.value,
    })
    job.value = { job_id: accepted.job_id, status: 'queued', result: null, error: null }
    pollTimer = setInterval(pollOnce, 1500)
  } catch (e) {
    submitError.value = e instanceof ApiError ? e.message : String(e)
  } finally {
    submitting.value = false
  }
}

async function pollOnce() {
  if (!job.value) return
  try {
    const status = await getJobStatus(job.value.job_id)
    job.value = status
    if (status.status === 'completed' || status.status === 'failed') {
      stopPolling()
      if (status.status === 'completed') {
        await onProcessed()
      }
    }
  } catch (e) {
    stopPolling()
    submitError.value = e instanceof ApiError ? e.message : String(e)
  }
}

async function onProcessed() {
  await refreshDocumentIds().catch(() => undefined)
  currentDocumentId.value = documentId.value
  router.push('/canonical')
}
</script>

<template>
  <div class="page">
    <h2>0. 导入 MinerU 解析结果</h2>
    <p class="hint">
      这里不是上传 PDF——<code>flat_json_path</code> / <code>raw_json_path</code>
      是 MinerU 已经在服务器本地跑完之后产出的两个 JSON 文件路径。填完这两个
      路径后点"开始处理"，管道会从 Stage -1 跑到 Stage 9（可能调用 LLM，
      耗时较长），完成后自动跳转到 Canonical 树编辑页。
    </p>

    <form class="import-form" @submit.prevent="submit">
      <label class="field">
        <span>document_id</span>
        <input v-model="documentId" placeholder="如 GBT36073_2025" :disabled="submitting || polling" />
      </label>
      <label class="field">
        <span>flat_json_path</span>
        <input
          v-model="flatJsonPath"
          placeholder="服务器本地路径，如 D:/.../flattened_tables_xxx.json"
          :disabled="submitting || polling"
        />
      </label>
      <label class="field">
        <span>raw_json_path</span>
        <input
          v-model="rawJsonPath"
          placeholder="服务器本地路径，MinerU content_list JSON"
          :disabled="submitting || polling"
        />
      </label>

      <div class="actions">
        <button type="submit" :disabled="submitting || polling">
          {{ submitting ? '提交中…' : polling ? '处理中…' : '开始处理' }}
        </button>
      </div>
    </form>

    <p v-if="submitError" class="error-text">失败：{{ submitError }}</p>

    <div v-if="job" class="job-panel" :class="{ fail: job.status === 'failed', ok: job.status === 'completed' }">
      <p>job_id：{{ job.job_id }}</p>
      <p>状态：{{ job.status }}</p>
      <p v-if="job.status === 'failed'" class="error-text">{{ job.error }}</p>
      <p v-if="job.status === 'completed'">处理完成，正在跳转到 Canonical 树编辑页…</p>
    </div>
  </div>
</template>

<style scoped>
.page {
  max-width: 720px;
}

.hint {
  color: var(--text-muted);
  margin-bottom: 16px;
}

.hint code {
  background: #f3f4f6;
  padding: 1px 4px;
  border-radius: 4px;
}

.import-form {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
}

.field input {
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 13px;
}

.actions {
  margin-top: 4px;
}

.actions button {
  padding: 8px 20px;
  background: var(--accent);
  color: #fff;
  border: none;
  border-radius: 6px;
}

.actions button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.error-text {
  color: var(--danger);
}

.job-panel {
  margin-top: 16px;
  padding: 12px 16px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: #fff;
}

.job-panel.ok {
  background: #f0fdf4;
  border-color: #bbf7d0;
}

.job-panel.fail {
  background: var(--danger-bg);
  border-color: #fecaca;
}
</style>
