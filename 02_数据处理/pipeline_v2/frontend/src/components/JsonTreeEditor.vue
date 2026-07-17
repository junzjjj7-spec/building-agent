<script setup lang="ts">
// components/JsonTreeEditor.vue
// ================================
// 通用 JSON 树编辑器，不针对具体 section_type（weighted_indicator_tree /
// scenario_matrix / grading_rule_table ...）做定制表单——canonical
// model 的每种 section 数据结构都不一样，MVP 阶段用一个通用递归编辑器
// 覆盖所有情况比给每种类型单独写表单更快出闭环。
//
// 用 (container, itemKey) 而不是直接传 data 值本身：object/array 是
// 引用传递，直接传 data 原地 mutate 没问题；但叶子节点是 string/
// number/boolean 这类按值传递的原始类型，子组件拿到的只是值的拷贝，
// 改了不会影响父对象。统一用"父容器 + 自己在容器里的 key"这一层间接，
// 才能对叶子节点也做 container[itemKey] = newValue 的原地修改。
// container 期望是 reactive() 包裹过的对象/数组，修改后父组件的视图
// 自动更新，不走 v-model/emit 那一套逐层传值。
//
// depth 控制默认展开层级：真实文档的 canonical model 可以有几万个
// 叶子节点（GBT36073 的 process_item_list 165 题展开后 9万+ DOM
// 节点），如果每一层都默认展开，`v-if="expanded"` 会在挂载时就把
// 整棵树全部实例化，页面会直接卡死——这是拿真实文档测出来的，不是
// 假设的风险。只默认展开浅层（depth < 2），更深的层级折叠，`v-if`
// 保证折叠的子树不会被挂载/创建组件实例，用户点开哪层才渲染哪层。

import { computed, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    container: Record<string, unknown> | unknown[]
    itemKey: string | number
    keyName?: string
    depth?: number
  }>(),
  { depth: 0 },
)

const expanded = ref(props.depth < 2)

const data = computed(() => (props.container as Record<string, unknown>)[props.itemKey as string])

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

function valueType(v: unknown): string {
  if (v === null || v === undefined) return 'null'
  if (Array.isArray(v)) return 'array'
  return typeof v
}

function updateScalar(newValue: string) {
  const original = data.value
  if (typeof original === 'number') {
    const n = Number(newValue)
    ;(props.container as Record<string, unknown>)[props.itemKey as string] = Number.isNaN(n) ? newValue : n
  } else {
    ;(props.container as Record<string, unknown>)[props.itemKey as string] = newValue
  }
}

function toggleBool() {
  ;(props.container as Record<string, unknown>)[props.itemKey as string] = !data.value
}

function removeArrayItem(index: number) {
  ;(data.value as unknown[]).splice(index, 1)
}
</script>

<template>
  <div class="node">
    <template v-if="isPlainObject(data)">
      <div class="node-header" @click="expanded = !expanded">
        <span class="toggle">{{ expanded ? '▾' : '▸' }}</span>
        <span v-if="keyName" class="key">{{ keyName }}</span>
        <span class="type-hint">{{ Object.keys(data).length }} 个字段</span>
      </div>
      <div v-if="expanded" class="children">
        <JsonTreeEditor
          v-for="k in Object.keys(data)"
          :key="k"
          :container="data"
          :item-key="k"
          :key-name="k"
          :depth="depth + 1"
        />
      </div>
    </template>

    <template v-else-if="Array.isArray(data)">
      <div class="node-header" @click="expanded = !expanded">
        <span class="toggle">{{ expanded ? '▾' : '▸' }}</span>
        <span v-if="keyName" class="key">{{ keyName }}</span>
        <span class="type-hint">[{{ data.length }}]</span>
      </div>
      <div v-if="expanded" class="children">
        <div v-for="(_, i) in data" :key="i" class="array-item">
          <JsonTreeEditor :container="data" :item-key="i" :key-name="String(i)" :depth="depth + 1" />
          <button class="remove-btn" title="删除这一项" @click="removeArrayItem(i)">✕</button>
        </div>
      </div>
    </template>

    <template v-else-if="valueType(data) === 'boolean'">
      <label class="leaf">
        <span v-if="keyName" class="key">{{ keyName }}</span>
        <input type="checkbox" :checked="data as boolean" @change="toggleBool" />
      </label>
    </template>

    <template v-else-if="data === null || data === undefined">
      <div class="leaf">
        <span v-if="keyName" class="key">{{ keyName }}</span>
        <span class="null-value">null</span>
      </div>
    </template>

    <template v-else>
      <div class="leaf">
        <span v-if="keyName" class="key">{{ keyName }}</span>
        <input
          class="value-input"
          :value="String(data)"
          @change="(e) => updateScalar((e.target as HTMLInputElement).value)"
        />
      </div>
    </template>
  </div>
</template>

<script lang="ts">
export default {
  name: 'JsonTreeEditor',
}
</script>

<style scoped>
.node {
  font-family: var(--mono);
  font-size: 13px;
}

.node-header {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  padding: 2px 0;
  user-select: none;
}

.node-header:hover {
  background: #f1f5f9;
}

.toggle {
  width: 12px;
  color: var(--text-muted);
}

.key {
  font-weight: 600;
  color: #0f172a;
}

.type-hint {
  color: var(--text-muted);
  font-size: 12px;
}

.children {
  margin-left: 18px;
  border-left: 1px solid var(--border);
  padding-left: 10px;
}

.array-item {
  display: flex;
  align-items: flex-start;
  gap: 4px;
}

.array-item > :first-child {
  flex: 1;
}

.remove-btn {
  border: none;
  background: none;
  color: var(--danger);
  font-size: 12px;
  padding: 2px 4px;
}

.leaf {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 2px 0;
}

.value-input {
  flex: 1;
  min-width: 120px;
  border: 1px solid transparent;
  padding: 2px 4px;
  border-radius: 3px;
  background: transparent;
}

.value-input:hover,
.value-input:focus {
  border-color: var(--border);
  background: #fff;
}

.null-value {
  color: var(--text-muted);
  font-style: italic;
}
</style>
