<script setup lang="ts">
import { lastScoreResult } from '../state/session'
</script>

<template>
  <div class="page">
    <h2>3. 计分结果</h2>

    <p v-if="!lastScoreResult" class="empty-hint">
      还没有计分结果——请先在"问卷作答"页提交答案。
    </p>

    <template v-else>
      <div v-if="!lastScoreResult.success" class="result-panel fail">
        <h3>作答校验未通过</h3>
        <ul>
          <li v-for="(e, i) in lastScoreResult.validation_errors" :key="i">{{ e }}</li>
        </ul>
      </div>

      <template v-else>
        <div v-if="lastScoreResult.mode === 'diagnostic'" class="result-panel">
          <h3>诊断模式（该文档没有官方评分公式）</h3>
          <p class="hint">
            系统只回显了题目级作答，不会臆造聚合分数/等级——这是管道
            "没有官方公式就不推断"的既定原则。
          </p>
        </div>

        <template v-else>
          <div class="score-summary">
            <div class="score-card">
              <div class="score-label">基础分</div>
              <div class="score-value">
                {{ lastScoreResult.foundation_score }} / {{ lastScoreResult.foundation_max }}
              </div>
            </div>
            <div class="score-card">
              <div class="score-label">达到等级</div>
              <div class="score-value">
                {{ lastScoreResult.achieved_level_label ?? '未达到任何等级' }}
              </div>
            </div>
          </div>

          <h3>等级判定明细</h3>
          <table class="rule-table">
            <thead>
              <tr>
                <th>等级</th>
                <th>基础分门槛</th>
                <th>场景数量门槛</th>
                <th>约束场景门槛</th>
                <th>是否满足</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="rule in lastScoreResult.grading_rule_evaluations"
                :key="rule.level"
                :class="{ satisfied: rule.satisfied }"
              >
                <td>{{ rule.level_label }}</td>
                <td>{{ lastScoreResult.foundation_score }} / {{ rule.foundation_score_min }}</td>
                <td>{{ rule.scenario_count }} / {{ rule.min_scenarios }}</td>
                <td>{{ rule.constraint_scenario_count }} / {{ rule.min_constraint_scenarios }}</td>
                <td>{{ rule.satisfied ? '✓' : '✗' }}</td>
              </tr>
            </tbody>
          </table>
        </template>
      </template>
    </template>
  </div>
</template>

<style scoped>
.page {
  max-width: 900px;
}

.empty-hint {
  color: var(--text-muted);
}

.hint {
  color: var(--text-muted);
}

.result-panel {
  padding: 12px 16px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: #fff;
  margin-bottom: 16px;
}

.result-panel.fail {
  background: var(--danger-bg);
  border-color: #fecaca;
}

.score-summary {
  display: flex;
  gap: 16px;
  margin-bottom: 24px;
}

.score-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 16px 24px;
  flex: 1;
}

.score-label {
  color: var(--text-muted);
  font-size: 13px;
  margin-bottom: 4px;
}

.score-value {
  font-size: 24px;
  font-weight: 700;
}

.rule-table {
  width: 100%;
  border-collapse: collapse;
  background: #fff;
}

.rule-table th,
.rule-table td {
  border: 1px solid var(--border);
  padding: 8px 12px;
  text-align: left;
  font-size: 13px;
}

.rule-table tr.satisfied {
  background: #f0fdf4;
}
</style>
