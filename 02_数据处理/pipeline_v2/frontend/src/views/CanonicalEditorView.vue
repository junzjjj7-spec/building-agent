<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import JsonTreeEditor from '../components/JsonTreeEditor.vue'
import GraphEditor from '../components/GraphEditor.vue'
import { ApiError, getCanonicalModel, rebuild } from '../api/client'
import type { RebuildResult } from '../api/types'
import { currentDocumentId } from '../state/session'

// JsonTreeEditor 用 (container, itemKey) 原地修改，根节点也要包一层
// 容器对象才能被同样的机制处理——{ root: canonicalModel }。
const wrapper = reactive<{ root: Record<string, unknown> | null }>({ root: null })

// sections 单独摘出来分流渲染：weighted_indicator_tree 走专用的
// GraphEditor（业务可读的图节点浏览/编辑），其余 section_type 仍走通用
// JsonTreeEditor 兜底——不是每种类型都值得单独做一套语义化组件，量入为出
// （见 memory: edit-ui-scope-matches-residual-errors）。
const topLevelKeys = computed(() =>
  wrapper.root ? Object.keys(wrapper.root).filter((k) => k !== 'sections') : [],
)
const sections = computed(() =>
  Array.isArray(wrapper.root?.sections) ? (wrapper.root!.sections as Record<string, unknown>[]) : [],
)

const loading = ref(false)
const loadError = ref('')
const rebuildResult = ref<RebuildResult | null>(null)
const rebuilding = ref(false)
const rebuildError = ref('')

async function loadModel(documentId: string) {
  if (!documentId) return
  loading.value = true
  loadError.value = ''
  rebuildResult.value = null
  try {
    wrapper.root = await getCanonicalModel(documentId)
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.message : String(e)
    wrapper.root = null
  } finally {
    loading.value = false
  }
}

watch(currentDocumentId, (id) => loadModel(id), { immediate: true })

async function doRebuild() {
  if (!currentDocumentId.value || !wrapper.root) return
  rebuilding.value = true
  rebuildError.value = ''
  rebuildResult.value = null
  try {
    rebuildResult.value = await rebuild(currentDocumentId.value, wrapper.root)
  } catch (e) {
    rebuildError.value = e instanceof ApiError ? e.message : String(e)
  } finally {
    rebuilding.value = false
  }
}
</script>

<template>
  <div class="page">
    <h2>1. Canonical 树查看 / 编辑</h2>
    <p class="hint">
      编辑下面的字段后点"重新生成"——只重跑 Stage 4.5~9（不调 LLM，秒级返回），
      问卷/计分页会读到最新的重建结果。
    </p>

    <p v-if="!currentDocumentId" class="empty-hint">请先在顶部选择一个文档。</p>
    <p v-else-if="loading">加载中…</p>
    <p v-else-if="loadError" class="error-text">加载失败：{{ loadError }}</p>

    <div v-else-if="wrapper.root" class="tree-panel">
      <JsonTreeEditor
        v-for="k in topLevelKeys"
        :key="k"
        :container="wrapper.root"
        :item-key="k"
        :key-name="k"
        :depth="1"
      />

      <div v-if="sections.length" class="sections-block">
        <div v-for="(section, i) in sections" :key="i" class="section-item">
          <template v-if="section.section_type === 'weighted_indicator_tree'">
            <h3 class="section-title">加权指标树（{{ section.section_id }}）</h3>
            <GraphEditor
              :primary-indicators="(section.data as any)?.primary_indicators ?? []"
              document-label="加权指标树"
            />
          </template>
          <template v-else>
            <JsonTreeEditor :container="sections" :item-key="i" :key-name="`sections[${i}]`" :depth="2" />
          </template>
        </div>
      </div>
    </div>

    <div v-if="wrapper.root" class="actions">
      <button :disabled="rebuilding" @click="doRebuild">
        {{ rebuilding ? '重新生成中…' : '重新生成（Rebuild）' }}
      </button>
    </div>

    <p v-if="rebuildError" class="error-text">重建请求失败：{{ rebuildError }}</p>

    <div v-if="rebuildResult" class="result-panel" :class="{ ok: rebuildResult.success, fail: !rebuildResult.success }">
      <h3>{{ rebuildResult.success ? '重建成功' : '重建失败' }}</h3>
      <template v-if="rebuildResult.validation_errors.length">
        <strong>Errors：</strong>
        <ul>
          <li v-for="(e, i) in rebuildResult.validation_errors" :key="i">{{ e }}</li>
        </ul>
      </template>
      <template v-if="rebuildResult.validation_warnings.length">
        <strong>Warnings：</strong>
        <ul>
          <li v-for="(w, i) in rebuildResult.validation_warnings" :key="i">{{ w }}</li>
        </ul>
      </template>
      <p v-if="rebuildResult.success" class="hint">
        已重建阶段：{{ rebuildResult.rebuilt_stages.join(', ') }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.page {
  max-width: 960px;
}

.hint {
  color: var(--text-muted);
  margin-bottom: 16px;
}

.empty-hint {
  color: var(--text-muted);
}

.error-text {
  color: var(--danger);
}

.tree-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 12px 16px;
  max-height: 60vh;
  overflow: auto;
}

.sections-block {
  margin-top: 12px;
  border-top: 1px solid var(--border);
  padding-top: 12px;
}

.section-item + .section-item {
  margin-top: 16px;
}

.section-title {
  font-size: 14px;
  margin: 0 0 8px;
}

.actions {
  margin-top: 16px;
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

.result-panel {
  margin-top: 16px;
  padding: 12px 16px;
  border-radius: 6px;
  border: 1px solid var(--border);
}

.result-panel.ok {
  background: #f0fdf4;
  border-color: #bbf7d0;
}

.result-panel.fail {
  background: var(--danger-bg);
  border-color: #fecaca;
}

.result-panel ul {
  margin: 4px 0 12px;
  padding-left: 20px;
}
</style>
