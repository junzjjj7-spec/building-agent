<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { currentDocumentId, documentIds, refreshDocumentIds } from './state/session'

const loadError = ref('')

onMounted(async () => {
  try {
    const ids = await refreshDocumentIds()
    if (!currentDocumentId.value && ids.length > 0) {
      currentDocumentId.value = ids[0]
    }
  } catch (e) {
    loadError.value = e instanceof Error ? e.message : String(e)
  }
})
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <span class="brand">pipeline_v2</span>
      <nav class="nav">
        <RouterLink to="/import">0. 导入解析结果</RouterLink>
        <RouterLink to="/canonical">1. Canonical 树</RouterLink>
        <RouterLink to="/questionnaire">2. 问卷作答</RouterLink>
        <RouterLink to="/score">3. 计分结果</RouterLink>
      </nav>
      <div class="doc-picker">
        <label for="doc-select">文档</label>
        <select id="doc-select" v-model="currentDocumentId">
          <option v-if="documentIds.length === 0" value="">（无可用文档）</option>
          <option v-for="id in documentIds" :key="id" :value="id">{{ id }}</option>
        </select>
      </div>
    </header>
    <p v-if="loadError" class="error-banner">加载文档列表失败：{{ loadError }}</p>
    <main class="content">
      <RouterView />
    </main>
  </div>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.topbar {
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 12px 24px;
  background: #1f2937;
  color: #f9fafb;
  flex-wrap: wrap;
}

.brand {
  font-weight: 700;
  white-space: nowrap;
}

.nav {
  display: flex;
  gap: 16px;
  flex: 1;
  min-width: 0;
}

.nav a {
  color: #d1d5db;
  text-decoration: none;
  white-space: nowrap;
  padding: 4px 0;
}

.nav a.router-link-active {
  color: #fff;
  border-bottom: 2px solid #60a5fa;
}

.doc-picker {
  display: flex;
  align-items: center;
  gap: 8px;
}

.doc-picker select {
  padding: 4px 8px;
}

.error-banner {
  margin: 0;
  padding: 8px 24px;
  background: #fee2e2;
  color: #991b1b;
}

.content {
  flex: 1;
  padding: 24px;
  background: #f9fafb;
}
</style>
