<script setup lang="ts">
// components/GraphEditor.vue
// ==============================
// weighted_indicator_tree 专用图节点浏览/编辑器——替代通用 JsonTreeEditor
// 在这一种 section_type 上的展示。设计依据见 2026-07-06 的草图讨论 +
// 2026-07-08 的布局重写决策：
//
//   - 双击节点展开下一层（一级→二级→采集项），单击节点弹出详情面板。
//   - 可编辑：名称、权重。不可编辑：题目原文/选项（question_text/
//     question_options）——原文不可变原则延伸到编辑 UI 上。
//   - 不做"替换节点"——Stage 1 不持久化候选列表，没有数据支撑这个操作。
//   - 删除节点：按比例自动重新分配剩余兄弟节点的权重。新增子节点：
//     权重给 0%、红色标记，必须手动改到合计 100% 才能提交 rebuild。
//
//   布局（2026-07-08 重写）：手写径向布局（旧版 673 行，固定角度扇形）
//   在节点数量、文本长度、分支不均衡的真实数据上会撞上重叠——不是参数
//   问题，是模型不对：树的形状是数据决定的，不是画一张固定节点数的
//   演示图。改用 d3-force（真正的物理模拟做布局/防重叠/自动散开）+
//   d3-zoom（平移缩放）+ d3-drag（拖拽并固定节点位置），做法上更接近
//   Neo4j Browser 那种可探索的力导向图。
//
//   分工边界（用户 2026-07-08 定死）：
//   - d3 只接管 SVG 图层里的 simulation/interaction，不接管整个组件 DOM——
//     节点/边的 DOM 结构仍由 Vue 的 v-for 声明式渲染，d3 只负责"这些
//     节点该在哪、缩放平移到哪"这两件事的计算和事件绑定。
//   - Vue 继续负责：数据转换（canonical 树 -> 图节点/边）、选中状态、
//     编辑/删除/新增的业务逻辑、详情面板、错误状态。
//   - 只服务 weighted_indicator_tree，不是通用全 canonical 图谱组件。
//   - 不改后端 canonical 数据结构，这里的 x/y/vx/vy/fx/fy 全部是纯前端
//     视图层状态，不会被序列化回 canonical model。

import { onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  type Simulation,
  type SimulationNodeDatum,
} from 'd3-force'
import { select } from 'd3-selection'
import { zoom, zoomIdentity, type D3ZoomEvent, type ZoomBehavior } from 'd3-zoom'
import { drag, type D3DragEvent } from 'd3-drag'

interface CollectionItem {
  indicator_id: string
  name: string
  weight: number
  weight_source?: string
  source_ref?: Record<string, unknown>
  question_sequence?: string
  question_text?: string
  question_options?: string[]
  question_type?: string
}

interface SecondaryIndicator {
  indicator_id: string
  name: string
  weight: number
  weight_source?: string
  collection_items?: CollectionItem[]
}

interface PrimaryIndicator {
  indicator_id: string
  name: string
  weight: number
  weight_source?: string
  secondary_indicators?: SecondaryIndicator[]
}

type RawNode = PrimaryIndicator | SecondaryIndicator | CollectionItem

const props = withDefaults(
  defineProps<{
    primaryIndicators: PrimaryIndicator[]
    documentLabel?: string
  }>(),
  { documentLabel: '加权指标树' },
)

// ── 图节点：只存"布局 + 树结构"元数据，不缓存 name/weight 等业务字段——
// 业务字段永远从 raw（canonical model 里的真实 reactive 对象）现读，
// 避免"编辑之后 SimNode 上的缓存值没同步"这类状态双写 bug。────────────

interface GraphNode extends SimulationNodeDatum {
  id: string
  level: 0 | 1 | 2 | 3
  raw: RawNode | null
  siblingsArray: unknown[] | null
  childCount: number
}

interface GraphLink {
  source: string | GraphNode
  target: string | GraphNode
}

function nodeName(n: GraphNode): string {
  return n.level === 0 ? props.documentLabel : (n.raw as { name: string }).name
}

function nodeWeight(n: GraphNode): number | null {
  return n.level === 0 ? null : (n.raw as { weight: number }).weight
}

function nodeQuestion(n: GraphNode): string | null {
  return n.level === 3 ? (n.raw as CollectionItem).question_text ?? null : null
}

function nodeQuestionOptions(n: GraphNode): string[] | null {
  return n.level === 3 ? (n.raw as CollectionItem).question_options ?? null : null
}

// ── 展开状态（纯 UI 状态，不属于 canonical model）───────────────────────

const expandedIds = reactive(new Set<string>())

function toggleExpand(node: GraphNode) {
  if (node.childCount === 0) return
  if (expandedIds.has(node.id)) expandedIds.delete(node.id)
  else expandedIds.add(node.id)
  syncSimulation()
}

// ── 数据转换：从 canonical 树 + expandedIds 算出"当前应该可见"的节点/边
// （Vue 负责的部分）。节点对象按 id 持久复用（simNodesById），已存在的
// 节点保留 d3 算出来的 x/y——展开新的一层不会让已经摆好的节点全部重新
// 洗牌，只有新出现的节点需要种一个初始位置。──────────────────────────

const CENTER_X = 400
const CENTER_Y = 300
const simNodesById = new Map<string, GraphNode>()

function upsertNode(
  id: string,
  level: 0 | 1 | 2 | 3,
  raw: RawNode | null,
  siblingsArray: unknown[] | null,
  childCount: number,
  parent: GraphNode | null,
  siblingIndex = 0,
  siblingTotal = 1,
): GraphNode {
  let node = simNodesById.get(id)
  if (!node) {
    // 新节点不能全部堆在父节点正上方（tiny jitter）——展开时一批新节点
    // 几乎重合会触发 forceCollide 的爆发式分离冲量，看起来就像被甩飞。
    // 改成按角度把新节点直接种在目标半径附近，模拟一启动就接近平衡位置。
    let x = CENTER_X
    let y = CENTER_Y
    if (parent) {
      const radius = LEVEL_LINK_DISTANCE[level] ?? 100
      const angle = (siblingIndex / Math.max(siblingTotal, 1)) * Math.PI * 2
      const jitter = () => (Math.random() - 0.5) * 10
      x = (parent.x ?? CENTER_X) + Math.cos(angle) * radius + jitter()
      y = (parent.y ?? CENTER_Y) + Math.sin(angle) * radius + jitter()
    }
    node = { id, x, y } as GraphNode
    simNodesById.set(id, node)
  }
  node.level = level
  node.raw = raw
  node.siblingsArray = siblingsArray
  node.childCount = childCount
  return node
}

function buildVisible(): { nodes: GraphNode[]; links: GraphLink[] } {
  const nodes: GraphNode[] = []
  const links: GraphLink[] = []

  const root = upsertNode('__root__', 0, null, null, props.primaryIndicators.length, null)
  nodes.push(root)

  function walk(
    raw: RawNode,
    siblingsArray: unknown[],
    level: 1 | 2 | 3,
    parent: GraphNode,
    siblingIndex: number,
    siblingTotal: number,
  ) {
    const childArray: unknown[] =
      level === 1
        ? (raw as PrimaryIndicator).secondary_indicators ?? []
        : level === 2
          ? (raw as SecondaryIndicator).collection_items ?? []
          : []
    const node = upsertNode(
      (raw as { indicator_id: string }).indicator_id,
      level,
      raw,
      siblingsArray,
      childArray.length,
      parent,
      siblingIndex,
      siblingTotal,
    )
    nodes.push(node)
    links.push({ source: parent.id, target: node.id })
    if (!expandedIds.has(node.id)) return
    const children = childArray as RawNode[]
    children.forEach((child, idx) => {
      walk(child, childArray, (level + 1) as 2 | 3, node, idx, children.length)
    })
  }

  if (expandedIds.has(root.id)) {
    props.primaryIndicators.forEach((pi, idx) => {
      walk(pi, props.primaryIndicators, 1, root, idx, props.primaryIndicators.length)
    })
  }

  return { nodes, links }
}

// ── d3-force 模拟：真正决定节点最终位置的地方 ──────────────────────────
// - forceLink：父子节点保持在目标距离附近（按层级给不同距离，浅层展开
//   半径大一点，深层小一点，视觉上还是能看出层级）。
// - forceManyBody：负电荷=互相排斥，避免不相连的节点挤在一起。
// - forceCollide：半径碰撞检测，这是修"叶子节点重叠"这个 bug 的关键——
//   不管分支多不均衡、文本多长，物理模拟都会把重叠的圆互相推开。
// - forceCenter：把整个图的质心拉回画布中心，防止越展开越漂移出视野。

const LEVEL_LINK_DISTANCE: Record<number, number> = { 1: 130, 2: 100, 3: 80 }

let simulation: Simulation<GraphNode, GraphLink> | null = null
const renderNodes = ref<GraphNode[]>([])
const renderLinks = ref<GraphLink[]>([])
let tickScheduled = false

function scheduleTickRender() {
  if (tickScheduled) return
  tickScheduled = true
  requestAnimationFrame(() => {
    tickScheduled = false
    // 触发 Vue 重新渲染节点位置：d3 在每个 tick 里原地改 node.x/node.y，
    // 不经过 Vue 的响应式代理，所以需要显式替换数组引用来触发更新。
    renderNodes.value = [...renderNodes.value]
  })
}

function syncSimulation() {
  const { nodes, links } = buildVisible()
  renderNodes.value = nodes
  renderLinks.value = links

  if (!simulation) return
  simulation.nodes(nodes)
  const linkForce = simulation.force('link') as ReturnType<typeof forceLink<GraphNode, GraphLink>>
  linkForce.links(links)
  simulation.alpha(0.6).restart()
}

// ── 缩放/平移（d3-zoom）+ 拖拽（d3-drag）：只接管 SVG 图层的交互，
// 节点/边的 DOM 仍由 Vue 声明式渲染。─────────────────────────────────

const svgEl = ref<SVGSVGElement | null>(null)
const zoomTransform = ref('translate(0,0) scale(1)')
let zoomBehavior: ZoomBehavior<SVGSVGElement, unknown> | null = null

const dragBehavior = drag<SVGGElement, GraphNode>()
  .clickDistance(4) // 移动距离小于这个阈值时，浏览器仍会照常触发 click/dblclick
  .on('start', (event: D3DragEvent<SVGGElement, GraphNode, GraphNode>) => {
    if (!event.active) simulation?.alphaTarget(0.3).restart()
    event.subject.fx = event.subject.x
    event.subject.fy = event.subject.y
  })
  .on('drag', (event: D3DragEvent<SVGGElement, GraphNode, GraphNode>) => {
    event.subject.fx = event.x
    event.subject.fy = event.y
  })
  .on('end', (event: D3DragEvent<SVGGElement, GraphNode, GraphNode>) => {
    if (!event.active) simulation?.alphaTarget(0)
    // 拖拽结束后保持固定（fx/fy 不清空）——这是用户主动摆放的位置，
    // 跟 Neo4j Browser 拖完节点会停在原地一致，不会被模拟力弹回去。
  })

function bindNodeRef(node: GraphNode, el: Element | null) {
  if (!el) return
  select(el as SVGGElement)
    .datum(node)
    .call(dragBehavior)
}

function resetView() {
  if (!svgEl.value || !zoomBehavior) return
  (select(svgEl.value) as any)
    .transition()
    .duration(300)
    .call(zoomBehavior.transform, zoomIdentity)
}

onMounted(() => {
  simulation = forceSimulation<GraphNode>([])
    .force('link', forceLink<GraphNode, GraphLink>([]).id((d) => d.id).distance((l) => {
      const target = l.target as GraphNode
      return LEVEL_LINK_DISTANCE[target.level] ?? 100
    }))
    .force('charge', forceManyBody().strength(-220))
    .force('collide', forceCollide<GraphNode>((d) => nodeRadius(d.level) + 8))
    .force('center', forceCenter(CENTER_X, CENTER_Y).strength(0.05))
    .on('tick', scheduleTickRender)

  syncSimulation()

  if (svgEl.value) {
    zoomBehavior = zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.3, 2.5])
      .on('zoom', (event: D3ZoomEvent<SVGSVGElement, unknown>) => {
        zoomTransform.value = event.transform.toString()
      })
    select(svgEl.value).call(zoomBehavior)
  }
})

onBeforeUnmount(() => {
  simulation?.stop()
})

// primaryIndicators 整体换掉（切换文档/section）时，旧节点的位置对新
// 数据没有意义，清空重来；只是内部字段编辑（改名/改权重）不会换引用，
// 不会触发这里。
watch(
  () => props.primaryIndicators,
  () => {
    simNodesById.clear()
    expandedIds.clear()
    syncSimulation()
  },
)

function nodeRadius(level: number): number {
  return level === 0 ? 40 : level === 1 ? 36 : level === 2 ? 32 : 28
}

function nodeColorClass(level: number): string {
  return level === 0 ? 'gray' : level === 1 ? 'purple' : level === 2 ? 'teal' : 'coral'
}

// ── 选中节点 + 详情面板 ──────────────────────────────────────────────

const selectedId = ref<string | null>(null)
const selectedNode = ref<GraphNode | null>(null)

function selectNode(node: GraphNode) {
  selectedId.value = node.id
  selectedNode.value = node
  lastMessage.value = ''
}

// ── 分组权重合计校验（同一批兄弟节点权重是否合计 100%）──────────────

function siblingWeightSum(node: GraphNode): number | null {
  if (!node.siblingsArray) return null
  return (node.siblingsArray as { weight?: number }[]).reduce(
    (s, item) => s + (Number(item.weight) || 0),
    0,
  )
}

function isGroupBalanced(node: GraphNode): boolean {
  const sum = siblingWeightSum(node)
  if (sum === null) return true
  return Math.abs(sum - 1) < 0.005
}

// ── 编辑：改名 / 权重 ─────────────────────────────────────────────────

const editingField = ref<'name' | 'weight' | null>(null)
const editDraft = ref('')

function startEdit(field: 'name' | 'weight') {
  if (!selectedNode.value) return
  editingField.value = field
  editDraft.value =
    field === 'name'
      ? nodeName(selectedNode.value)
      : String(Math.round((nodeWeight(selectedNode.value) ?? 0) * 1000) / 10)
}

function commitEdit() {
  const node = selectedNode.value
  if (!node || !node.raw || !editingField.value) return
  if (editingField.value === 'name') {
    ;(node.raw as { name: string }).name = editDraft.value
  } else {
    const pct = Number(editDraft.value)
    if (!Number.isNaN(pct)) {
      ;(node.raw as { weight: number }).weight = Math.round((pct / 100) * 10000) / 10000
    }
  }
  editingField.value = null
}

function cancelEdit() {
  editingField.value = null
}

// ── 删除：从 siblingsArray 移除，剩余兄弟按比例重新分配权重合计到 100% ──

const lastMessage = ref('')

function deleteSelected() {
  const node = selectedNode.value
  if (!node || !node.raw || !node.siblingsArray) return
  const arr = node.siblingsArray as { weight?: number }[]
  const idx = arr.indexOf(node.raw as never)
  if (idx === -1) return
  arr.splice(idx, 1)
  const remainingSum = arr.reduce((s, item) => s + (Number(item.weight) || 0), 0)
  if (remainingSum > 0) {
    const scale = 1 / remainingSum
    arr.forEach((item) => {
      item.weight = Math.round((Number(item.weight) || 0) * scale * 10000) / 10000
    })
  }
  expandedIds.delete(node.id)
  simNodesById.delete(node.id)
  selectedId.value = null
  selectedNode.value = null
  lastMessage.value = '权重已自动重新分配'
  syncSimulation()
}

// ── 新增子节点：权重给 0%，红色标记，需要手动配平 ─────────────────────

function addChild() {
  const node = selectedNode.value
  if (!node || !node.raw || node.level === 0 || node.level === 3) return
  const newId = 'NEW_' + Math.random().toString(36).slice(2, 10)
  if (node.level === 1) {
    const pi = node.raw as PrimaryIndicator
    pi.secondary_indicators = pi.secondary_indicators ?? []
    pi.secondary_indicators.push({ indicator_id: newId, name: '新指标', weight: 0, weight_source: 'user_added' })
  } else if (node.level === 2) {
    const si = node.raw as SecondaryIndicator
    si.collection_items = si.collection_items ?? []
    si.collection_items.push({ indicator_id: newId, name: '新采集项', weight: 0, weight_source: 'user_added' })
  }
  expandedIds.add(node.id)
  lastMessage.value = '已新增，权重 0%，需手动调整到合计 100% 才能提交'
  syncSimulation()
}
</script>

<template>
  <div class="graph-editor">
    <div class="graph-pane">
    <div class="toolbar">
      <p class="hint">双击节点展开下一层，单击节点查看详情和操作；拖动节点可固定位置，滚轮/拖动空白处缩放平移</p>
      <button class="reset-btn" @click="resetView">重置视图</button>
    </div>

    <svg ref="svgEl" viewBox="0 0 800 600" class="graph-svg">
      <g :transform="zoomTransform">
        <line
          v-for="(link, i) in renderLinks"
          :key="i"
          :x1="(link.source as GraphNode).x ?? 0"
          :y1="(link.source as GraphNode).y ?? 0"
          :x2="(link.target as GraphNode).x ?? 0"
          :y2="(link.target as GraphNode).y ?? 0"
          class="edge"
        />
        <g
          v-for="node in renderNodes"
          :key="node.id"
          :ref="(el) => bindNodeRef(node, el as Element | null)"
          :transform="`translate(${node.x ?? 0}, ${node.y ?? 0})`"
          class="node"
          :class="[`c-${nodeColorClass(node.level)}`, { selected: node.id === selectedId }]"
          @click="selectNode(node)"
          @dblclick="toggleExpand(node)"
        >
          <circle :r="nodeRadius(node.level)" />
          <text class="t" text-anchor="middle" dy="4">{{ nodeName(node) }}</text>
          <text
            v-if="node.childCount > 0 && !expandedIds.has(node.id)"
            class="ts"
            text-anchor="middle"
            :y="nodeRadius(node.level) + 16"
          >
            {{ node.childCount }} 个子项
          </text>
          <text
            v-if="node.level > 0 && !isGroupBalanced(node) && node.siblingsArray && node.siblingsArray[0] === node.raw"
            class="warn"
            text-anchor="middle"
            :y="-nodeRadius(node.level) - 10"
          >
            ⚠ 本组权重未合计 100%
          </text>
        </g>
      </g>
    </svg>

    <div class="legend">
      <span><i class="dot purple" />一级指标</span>
      <span><i class="dot teal" />二级指标</span>
      <span><i class="dot coral" />采集项（叶子）</span>
    </div>
    </div>

    <div class="detail-pane">
    <div class="panel">
      <template v-if="!selectedNode">
        <p class="muted">单击任意节点，查看详情和可用操作。</p>
      </template>
      <template v-else>
        <div class="panel-header">
          <span class="level-badge">{{
            selectedNode.level === 0
              ? '文档'
              : selectedNode.level === 1
                ? '一级指标'
                : selectedNode.level === 2
                  ? '二级指标'
                  : '采集项'
          }}</span>

          <template v-if="editingField === 'name'">
            <input v-model="editDraft" class="edit-input" @keyup.enter="commitEdit" />
            <button @click="commitEdit">确定</button>
            <button @click="cancelEdit">取消</button>
          </template>
          <template v-else>
            <span class="node-name">{{ nodeName(selectedNode) }}</span>
            <button v-if="selectedNode.level > 0" class="icon-btn" title="改名" @click="startEdit('name')">
              改名
            </button>
          </template>

          <span v-if="nodeWeight(selectedNode) !== null" class="weight-badge">
            <template v-if="editingField === 'weight'">
              <input v-model="editDraft" class="edit-input weight" @keyup.enter="commitEdit" />%
              <button @click="commitEdit">确定</button>
              <button @click="cancelEdit">取消</button>
            </template>
            <template v-else>
              <span :class="{ zero: nodeWeight(selectedNode) === 0 }">
                {{ Math.round((nodeWeight(selectedNode) ?? 0) * 1000) / 10 }}%
              </span>
              <button class="icon-btn" title="改权重" @click="startEdit('weight')">改权重</button>
            </template>
          </span>
        </div>

        <p v-if="!isGroupBalanced(selectedNode)" class="warn-text">
          本组（同级兄弟节点）权重合计不是 100%，提交重新生成前需要调整。
        </p>

        <template v-if="nodeQuestion(selectedNode)">
          <div class="readonly-label"><i class="ti ti-lock" aria-hidden="true" />题目原文（只读）</div>
          <p class="question-text">{{ nodeQuestion(selectedNode) }}</p>
          <ul v-if="nodeQuestionOptions(selectedNode)" class="options-list">
            <li v-for="(opt, i) in nodeQuestionOptions(selectedNode) ?? []" :key="i">{{ opt }}</li>
          </ul>
        </template>

        <div class="actions">
          <button v-if="selectedNode.level > 0" class="danger" @click="deleteSelected">删除节点</button>
          <button v-if="selectedNode.level === 1 || selectedNode.level === 2" @click="addChild">新增子节点</button>
        </div>

        <p v-if="lastMessage" class="last-message">{{ lastMessage }}</p>
      </template>
    </div>
    </div>
  </div>
</template>

<style scoped>
.graph-editor {
  max-width: 100%;
  display: flex;
  align-items: flex-start;
  gap: 16px;
}

.graph-pane {
  flex: 1;
  min-width: 0;
}

.detail-pane {
  width: 300px;
  flex-shrink: 0;
  position: sticky;
  top: 16px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.hint {
  color: var(--text-muted);
  font-size: 13px;
  margin: 0;
}

.reset-btn {
  flex-shrink: 0;
  font-size: 12px;
  padding: 4px 12px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: #fff;
  cursor: pointer;
}

.graph-svg {
  width: 100%;
  height: 520px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 6px;
  cursor: grab;
}

.graph-svg:active {
  cursor: grabbing;
}

.edge {
  stroke: #cbd5e1;
  stroke-width: 1.5;
}

.node circle {
  cursor: pointer;
  stroke: transparent;
  stroke-width: 3;
}

.node.selected circle {
  stroke: #1f2937;
}

.node .t {
  font-size: 12px;
  fill: #0f172a;
  pointer-events: none;
}

.node .ts {
  font-size: 10px;
  fill: #64748b;
  pointer-events: none;
}

.node .warn {
  font-size: 10px;
  fill: #b45309;
  pointer-events: none;
}

.c-purple circle {
  fill: #ede9fe;
}
.c-teal circle {
  fill: #ccfbf1;
}
.c-coral circle {
  fill: #fee2d5;
}
.c-gray circle {
  fill: #e5e7eb;
}

.legend {
  display: flex;
  gap: 16px;
  font-size: 12px;
  color: var(--text-muted);
  margin: 8px 0 16px;
}

.legend span {
  display: flex;
  align-items: center;
  gap: 6px;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}
.dot.purple {
  background: #a78bfa;
}
.dot.teal {
  background: #2dd4bf;
}
.dot.coral {
  background: #fb923c;
}

.panel {
  background: #f9fafb;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 12px 16px;
  min-height: 80px;
}

.muted {
  color: var(--text-muted);
  font-size: 13px;
  margin: 0;
}

.panel-header {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.level-badge {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 4px;
  background: #e5e7eb;
  color: #374151;
}

.node-name {
  font-weight: 600;
}

.weight-badge {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}

.weight-badge .zero {
  color: #b91c1c;
  font-weight: 600;
}

.icon-btn {
  font-size: 12px;
  padding: 2px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: #fff;
}

.edit-input {
  padding: 2px 6px;
  font-size: 13px;
  border: 1px solid var(--border);
  border-radius: 4px;
}

.edit-input.weight {
  width: 48px;
  text-align: right;
}

.warn-text {
  font-size: 12px;
  color: #b45309;
  margin: 4px 0 8px;
}

.readonly-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 4px;
}

.question-text {
  font-size: 13px;
  margin: 0 0 8px;
}

.options-list {
  font-size: 13px;
  color: #374151;
  margin: 0 0 8px;
  padding-left: 20px;
}

.actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}

.actions button {
  font-size: 12px;
  padding: 4px 12px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: #fff;
}

.actions .danger {
  color: #b91c1c;
  border-color: #fca5a5;
}

.last-message {
  font-size: 12px;
  color: var(--text-muted);
  margin: 8px 0 0;
}
</style>
