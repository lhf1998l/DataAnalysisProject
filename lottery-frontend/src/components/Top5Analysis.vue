<template>
  <div class="top5-analysis">
    <el-card shadow="hover" class="controls-card">
      <div class="controls-row">
        <div class="control-field">
          <span class="control-label">目标期号</span>
          <el-input
            v-model.trim="issueNo"
            inputmode="numeric"
            placeholder="如 20260901661"
            class="issue-input"
            @keyup.enter="analyze"
          />
        </div>
        <div class="control-field">
          <span class="control-label">回看月份</span>
          <el-select v-model="monthsBack" class="months-select">
            <el-option v-for="m in monthOptions" :key="m" :label="`前 ${m} 个月`" :value="m" />
          </el-select>
        </div>
        <el-button type="primary" :loading="busy" @click="analyze">{{ busy ? '分析中...' : '分析' }}</el-button>
      </div>
    </el-card>

    <div class="status-line">
      <span class="summary-text">{{ summary }}</span>
      <span v-if="busy" class="loading-text">查询中 {{ elapsed }}s</span>
    </div>

    <el-row :gutter="16" class="overview-row">
      <el-col :xs="24" :sm="12" :md="6">
        <el-card shadow="hover" class="overview-card">
          <template #header><span>权重</span></template>
          <div class="weights-grid">
            <div v-for="(value, key) in weights" :key="key" class="weight-block">
              <span>{{ weightLabels[key] }}</span>
              <strong>{{ fmtPct(value) }}</strong>
            </div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :sm="12" :md="6">
        <el-card shadow="hover" class="overview-card">
          <template #header><span>数据覆盖</span></template>
          <div class="coverage-list">
            <div v-for="row in coverage" :key="row.month" class="coverage-row">
              <strong>{{ row.month }}</strong>
              <span>{{ row.records }} 条</span>
              <span>{{ row.days }} 天</span>
            </div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :md="12">
        <el-card shadow="hover" class="overview-card">
          <template #header><span>同日同序号</span></template>
          <div class="analogs-list">
            <div v-if="!analogs.length" class="empty-text">没有找到前三个月同日同序号记录。</div>
            <div v-for="row in analogs" :key="row.issue_no" class="analog-row">
              <strong>{{ row.issue_no }}</strong>
              <code>{{ rowNumbers(row) }}</code>
            </div>
            <div v-if="actualRow" class="analog-row actual-row">
              <strong>{{ actualRow.issue_no }}</strong>
              <code>{{ rowNumbers(actualRow) }}</code>
            </div>
            <div v-else class="empty-text">目标期号暂无实际开奖记录。</div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="hover">
      <template #header>
        <div class="card-header">
          <span>每个位置 Top5</span>
        </div>
      </template>
      <p class="section-desc">分数越高，表示在同日、同序号、近30天和整体维度上的综合参考更强。</p>
      <el-row :gutter="16">
        <el-col v-for="position in positions" :key="position.position" :xs="24" :lg="12" class="position-col">
          <div class="position-card">
            <header class="position-head">
              <h3>ball_{{ position.position }}</h3>
              <span>Top5</span>
            </header>
            <el-table
              :data="position.top5"
              size="small"
              :row-class-name="hitRowClass"
              class="position-table"
            >
              <el-table-column label="#" width="52" align="center">
                <template #default="{ $index }"><span class="rank">{{ $index + 1 }}</span></template>
              </el-table-column>
              <el-table-column label="号" width="56" align="center">
                <template #default="{ row }"><span class="ball-value">{{ row.value }}</span></template>
              </el-table-column>
              <el-table-column label="分" width="70" align="center">
                <template #default="{ row }"><strong>{{ row.score }}</strong></template>
              </el-table-column>
              <el-table-column label="同日" align="center">
                <template #default="{ row }">{{ row.counts.same_day }}</template>
              </el-table-column>
              <el-table-column label="同序" align="center">
                <template #default="{ row }">{{ row.counts.same_seq }}</template>
              </el-table-column>
              <el-table-column label="近30天" align="center">
                <template #default="{ row }">{{ row.counts.recent_30d }}</template>
              </el-table-column>
              <el-table-column label="总" align="center">
                <template #default="{ row }">{{ row.counts.overall }}</template>
              </el-table-column>
            </el-table>
          </div>
        </el-col>
      </el-row>
    </el-card>
  </div>
</template>

<script setup>
import { onBeforeUnmount, ref } from 'vue'
import axios from 'axios'

const ANALYZE_URL = '/analyzer/api/analyze'

const weightLabels = {
  same_day: '同日',
  same_seq: '同序号',
  recent_30d: '近30天',
  overall: '整体',
}
const monthOptions = [3, 4, 5, 6]

const issueNo = ref('20260901661')
const monthsBack = ref(3)
const busy = ref(false)
const elapsed = ref(0)
const summary = ref('输入期号后点击分析，结果会从数据库实时读取。')
const weights = ref(null)
const coverage = ref([])
const analogs = ref([])
const actualRow = ref(null)
const positions = ref([])

let activeController = null
let timer = null
let startedAt = 0

function fmtPct(value) {
  return `${Math.round(value * 100)}%`
}

function rowNumbers(row) {
  return Array.from({ length: 10 }, (_, index) => row[`ball_${index + 1}`]).join(' ')
}

function stopTimer() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function resetResults() {
  weights.value = null
  coverage.value = []
  analogs.value = []
  actualRow.value = null
  positions.value = []
}

function hitRowClass({ row }) {
  return row.actual_hit ? 'hit-row' : ''
}

async function analyze() {
  if (activeController) activeController.abort()
  activeController = new AbortController()
  startedAt = Date.now()
  elapsed.value = 0

  busy.value = true
  summary.value = '正在连接数据库并计算 Top5...'
  resetResults()
  timer = setInterval(() => {
    elapsed.value = Math.max(1, Math.round((Date.now() - startedAt) / 1000))
  }, 1000)

  try {
    const response = await axios.post(
      ANALYZE_URL,
      {
        issue_no: issueNo.value.trim(),
        months_back: Number(monthsBack.value),
      },
      { signal: activeController.signal }
    )
    const data = response.data

    const seconds = ((Date.now() - startedAt) / 1000).toFixed(1)
    summary.value = `${data.issue_no}，参考月份：${data.months.join('、')}，序号：${data.target_seq}，近30天：${data.recent_range.start}~${data.recent_range.end}，耗时 ${seconds}s`
    weights.value = data.weights
    coverage.value = data.coverage || []
    analogs.value = data.analogs || []
    actualRow.value = data.actual || null
    positions.value = data.positions || []
  } catch (error) {
    if (!axios.isCancel(error)) {
      summary.value =
        (error.response && error.response.data && error.response.data.detail) ||
        error.message ||
        '分析失败'
      resetResults()
    }
  } finally {
    stopTimer()
    busy.value = false
    activeController = null
  }
}

onBeforeUnmount(() => {
  if (activeController) activeController.abort()
  stopTimer()
})
</script>

<style scoped>
.controls-card {
  margin-bottom: 14px;
}

.controls-row {
  display: flex;
  align-items: flex-end;
  gap: 14px;
  flex-wrap: wrap;
}

.control-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.control-label {
  color: #55627a;
  font-size: 13px;
  font-weight: 500;
}

.issue-input {
  width: 220px;
}

.months-select {
  width: 150px;
}

.status-line {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}

.summary-text {
  color: #2f3f5c;
  font-size: 13.5px;
}

.loading-text {
  color: var(--app-primary, #2563eb);
  font-weight: 600;
  font-size: 13px;
  white-space: nowrap;
}

.overview-row {
  margin-bottom: 16px;
}

.overview-card {
  min-height: 160px;
}

.weights-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.weight-block {
  padding: 10px;
  border-radius: 8px;
  background: #f2f7fd;
  border-left: 3px solid var(--app-primary, #2563eb);
}

.weight-block span {
  display: block;
  color: #98a2b3;
  font-size: 12px;
}

.weight-block strong {
  display: block;
  margin-top: 6px;
  font-size: 18px;
  color: var(--app-primary-deep, #16324f);
}

.coverage-list,
.analogs-list {
  display: flex;
  flex-direction: column;
}

.coverage-row,
.analog-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px solid var(--app-border, #e8ecf2);
  font-size: 13px;
}

.analog-row code {
  color: var(--app-primary, #2563eb);
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 12.5px;
  white-space: nowrap;
}

.analog-row.actual-row {
  color: #d9464b;
  font-weight: 700;
}

.analog-row.actual-row code {
  color: #d9464b;
}

.empty-text {
  color: #98a2b3;
  font-size: 13px;
  padding: 4px 0;
}

.section-desc {
  margin: 0 0 12px;
  color: #98a2b3;
  font-size: 13px;
}

.position-col {
  margin-bottom: 16px;
}

.position-card {
  border: 1px solid var(--app-border, #e8ecf2);
  border-radius: 10px;
  overflow: hidden;
}

.position-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 14px;
  background: linear-gradient(90deg, var(--app-primary-deep, #16324f), #1f4d78);
  color: #fff;
}

.position-head h3 {
  margin: 0;
  font-size: 15px;
}

.position-head span {
  color: rgba(255, 255, 255, 0.72);
  font-size: 12px;
  font-weight: 700;
}

.position-table {
  width: 100%;
}

.rank {
  display: inline-grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: #f1f4f9;
  color: #98a2b3;
  font-size: 12px;
  font-weight: 700;
}

.ball-value {
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 999px;
  background: var(--app-primary, #2563eb);
  color: #fff;
  font-weight: 700;
  font-size: 12.5px;
}

:deep(.position-table .el-table__cell) {
  padding: 6px 0;
}

:deep(.position-table tr.hit-row td.el-table__cell) {
  background: #fef0f0;
}

:deep(.position-table tr.hit-row .ball-value) {
  background: #d9464b;
}
</style>
