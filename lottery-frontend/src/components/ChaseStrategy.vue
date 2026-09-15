<template>
  <div class="chase-strategy">
    <el-card shadow="hover" class="controls-card">
      <div class="controls-row">
        <div class="control-field">
          <span class="control-label">起始期号</span>
          <el-input
            v-model.trim="issueNo"
            inputmode="numeric"
            placeholder="如 20260908652"
            class="issue-input"
            @keyup.enter="analyzeStrategy"
          />
        </div>
        <div class="control-field">
          <span class="control-label">回看范围</span>
          <el-select v-model="lookbackMode" class="lookback-select">
            <el-option label="近一个月（截至到今天的1个月）" value="recent_1m" />
            <el-option label="近两个月（截止到今天的两个月）" value="recent_2m" />
            <el-option label="上个月（当前月的上个月）" value="previous_month" />
          </el-select>
        </div>
        <div class="control-field">
          <span class="control-label">手动名次</span>
          <el-select v-model="manualPosition" class="position-select">
            <el-option label="使用推荐" value="" />
            <el-option v-for="n in 10" :key="n" :label="`第 ${n} 名`" :value="String(n)" />
          </el-select>
        </div>
        <el-button type="primary" :loading="busy" @click="analyzeStrategy">{{ busy ? '分析中...' : '分析追号' }}</el-button>
      </div>
    </el-card>

    <div class="status-line">
      <span class="summary-text">{{ summary }}</span>
      <span v-if="busy" class="loading-text">查询中 {{ elapsed }}s</span>
    </div>

    <el-row :gutter="16" class="strategy-layout">
      <el-col :xs="24" :md="12">
        <el-card shadow="hover" class="pick-card">
          <template #header><span>推荐策略</span></template>
          <div v-if="!pick" class="empty-text">没有足够历史窗口做回测。</div>
          <div v-else class="strategy-pick">
            <div class="pick-number">第 {{ pick.recommendedPosition }} 名</div>
            <div class="pick-stats">
              <div class="pick-stat"><span>6期胜率</span><strong>{{ pick.winRate }}%</strong></div>
              <div class="pick-stat"><span>回测窗口</span><strong>{{ pick.windows }}</strong></div>
              <div class="pick-stat"><span>平均命中</span><strong>{{ pick.avgHits }}</strong></div>
              <div class="pick-stat"><span>平均首中</span><strong>{{ pick.avgFirstHitStep }}</strong></div>
            </div>
            <div v-if="crossModes.length" class="cross-block">
              <div class="cross-title">交叉验证：{{ crossRule }}</div>
              <div class="cross-modes">
                <div v-for="m in crossModes" :key="m.mode" class="cross-mode">
                  <span>{{ m.label }}</span>
                  <em>第{{ m.rank }}名</em>
                  <small>{{ m.winRate }}%</small>
                </div>
              </div>
            </div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :md="12">
        <el-card shadow="hover" class="pick-card">
          <template #header><span>名次回测排行（当前回看范围）</span></template>
          <div class="ranking-list">
            <div
              v-for="row in rankingRows"
              :key="row.position"
              class="ranking-row"
              :class="{ best: row.position === recommendedPosition }"
            >
              <span>{{ rankingRows.indexOf(row) + 1 }}</span>
              <strong>第 {{ row.position }} 名</strong>
              <em>{{ row.winRate }}%</em>
              <small>{{ row.wins }}/{{ row.windows }} 组</small>
              <el-tag
                v-if="crossValidatedPositions.includes(row.position)"
                size="small"
                type="success"
                effect="plain"
                class="cross-tag"
              >三区间前列</el-tag>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-row :gutter="16">
      <el-col :xs="24" :md="12" class="run-col">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span>自动推荐 6期表</span>
              <span class="run-note">{{ autoRunNote }}</span>
            </div>
          </template>
          <el-table :data="autoRun" size="small" :row-class-name="hitRowClass" class="run-table">
            <el-table-column label="期" width="48" align="center">
              <template #default="{ row }">{{ row.step }}</template>
            </el-table-column>
            <el-table-column label="期号" width="130" align="center">
              <template #default="{ row }">{{ row.issue_no }}</template>
            </el-table-column>
            <el-table-column label="Top5" min-width="170">
              <template #default="{ row }">
                <div class="mini-balls">
                  <span
                    v-for="value in row.top5"
                    :key="value"
                    class="mini-ball"
                    :class="{ 'hit-ball': value === row.actual_value }"
                  >{{ value }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="开奖号" width="76" align="center">
              <template #default="{ row }">{{ row.actual_value || '-' }}</template>
            </el-table-column>
            <el-table-column label="结果" width="76" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="累计" width="60" align="center">
              <template #default="{ row }">{{ row.cumulative_hits }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
      <el-col :xs="24" :md="12" class="run-col">
        <el-card shadow="hover">
          <template #header>
            <div class="card-header">
              <span>手动模拟 6期表</span>
              <span class="run-note">{{ manualRunNote }}</span>
            </div>
          </template>
          <el-table :data="manualRun" size="small" :row-class-name="hitRowClass" class="run-table">
            <el-table-column label="期" width="48" align="center">
              <template #default="{ row }">{{ row.step }}</template>
            </el-table-column>
            <el-table-column label="期号" width="130" align="center">
              <template #default="{ row }">{{ row.issue_no }}</template>
            </el-table-column>
            <el-table-column label="Top5" min-width="170">
              <template #default="{ row }">
                <div class="mini-balls">
                  <span
                    v-for="value in row.top5"
                    :key="value"
                    class="mini-ball"
                    :class="{ 'hit-ball': value === row.actual_value }"
                  >{{ value }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="开奖号" width="76" align="center">
              <template #default="{ row }">{{ row.actual_value || '-' }}</template>
            </el-table-column>
            <el-table-column label="结果" width="76" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="累计" width="60" align="center">
              <template #default="{ row }">{{ row.cumulative_hits }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import axios from 'axios'

const STRATEGY_URL = '/analyzer/api/strategy'

const issueNo = ref('20260908652')
const lookbackMode = ref('recent_1m')
const manualPosition = ref('')
const busy = ref(false)
const elapsed = ref(0)
const summary = ref('输入起始期号后点击分析，系统会模拟连续 6 个期号。')
const recommendedPosition = ref(null)
const bestRow = ref(null)
const rankingRows = ref([])
const crossValidation = ref(null)
const autoRun = ref([])
const manualRun = ref([])
const autoRunNote = ref('')
const manualRunNote = ref('')

let activeController = null
let timer = null
let startedAt = 0

const MODE_LABELS = { recent_1m: '近一个月', recent_2m: '近两个月', previous_month: '上个月' }

const pick = computed(() => {
  if (recommendedPosition.value === null || !bestRow.value) return null
  return {
    recommendedPosition: recommendedPosition.value,
    winRate: bestRow.value.win_rate,
    windows: bestRow.value.windows,
    avgHits: bestRow.value.avg_hits,
    avgFirstHitStep: bestRow.value.avg_first_hit_step || '-',
  }
})

const crossRule = computed(() => (crossValidation.value ? crossValidation.value.rule : ''))

const crossModes = computed(() => {
  const cv = crossValidation.value
  if (!cv || !cv.selected || !cv.selected.ranks) return []
  return Object.keys(cv.selected.ranks).map((mode) => ({
    mode,
    label: MODE_LABELS[mode] || mode,
    rank: cv.selected.ranks[mode],
    winRate: cv.selected.win_rates ? cv.selected.win_rates[mode] : '-',
    avgHits: cv.selected.avg_hits ? cv.selected.avg_hits[mode] : '-',
  }))
})

const crossValidatedPositions = computed(() => {
  const cv = crossValidation.value
  if (!cv || !cv.modes) return []
  const modes = Object.values(cv.modes)
  const topK = cv.top_k || 3
  return [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].filter((position) =>
    modes.every((mode) => {
      const entry = (mode.ranking || []).find((item) => item.position === position)
      return entry && entry.rank <= topK
    })
  )
})

function stopTimer() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function resetResults() {
  recommendedPosition.value = null
  bestRow.value = null
  rankingRows.value = []
  crossValidation.value = null
  autoRun.value = []
  manualRun.value = []
  autoRunNote.value = ''
  manualRunNote.value = ''
}

function statusText(status) {
  if (status === 'hit') return '中'
  if (status === 'miss') return '未中'
  return '待开'
}

function statusTagType(status) {
  if (status === 'hit') return 'success'
  if (status === 'miss') return 'danger'
  return 'info'
}

function hitRowClass({ row }) {
  return row.hit ? 'hit-row' : ''
}

async function analyzeStrategy() {
  if (activeController) activeController.abort()
  activeController = new AbortController()
  startedAt = Date.now()
  elapsed.value = 0

  busy.value = true
  summary.value = '正在回测名次并模拟连续 6 期...'
  resetResults()
  timer = setInterval(() => {
    elapsed.value = Math.max(1, Math.round((Date.now() - startedAt) / 1000))
  }, 1000)

  try {
    const manual = manualPosition.value ? Number(manualPosition.value) : null
    const response = await axios.post(
      STRATEGY_URL,
      {
        issue_no: issueNo.value.trim(),
        lookback_mode: lookbackMode.value,
        chase_count: 6,
        manual_position: manual,
      },
      { signal: activeController.signal }
    )
    const data = response.data

    const seconds = ((Date.now() - startedAt) / 1000).toFixed(1)
    const lookbackRange = data.lookback_range
      ? `${data.lookback_range.start}~${data.lookback_range.end}`
      : data.months.join('、')
    summary.value = `${data.base_issue_no}，连续期号：${data.issue_nos.join('、')}，回看范围：${data.lookback_label}（${lookbackRange}），耗时 ${seconds}s`

    recommendedPosition.value = data.recommended_position
    rankingRows.value = (data.ranking || []).slice(0, 10)
    const recommendedRow = (data.ranking || []).find(
      (item) => item.position === data.recommended_position
    )
    bestRow.value = recommendedRow || (data.ranking && data.ranking.length ? data.ranking[0] : null)
    crossValidation.value = data.cross_validation || null
    autoRun.value = data.auto_run || []
    manualRun.value = data.manual_run || []
    autoRunNote.value = `自动推荐固定追第 ${data.recommended_position} 名`
    manualRunNote.value = `手动模拟固定追第 ${data.manual_position} 名`
  } catch (error) {
    if (!axios.isCancel(error)) {
      summary.value =
        (error.response && error.response.data && error.response.data.detail) ||
        error.message ||
        '追号分析失败'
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

.lookback-select {
  width: 260px;
}

.position-select {
  width: 140px;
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

.strategy-layout {
  margin-bottom: 16px;
}

.pick-card {
  min-height: 180px;
}

.strategy-pick {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pick-number {
  font-size: 28px;
  font-weight: 800;
  color: var(--app-primary-deep, #16324f);
}

.pick-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.pick-stat {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f2f7fd;
  border-left: 3px solid var(--app-primary, #2563eb);
  color: #98a2b3;
  font-size: 13px;
}

.pick-stat strong {
  display: block;
  margin-top: 6px;
  color: var(--app-primary-deep, #16324f);
  font-size: 17px;
}

.ranking-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ranking-row {
  display: grid;
  grid-template-columns: 32px 1fr 70px 90px auto;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border-radius: 8px;
  background: #f4f6fa;
  font-size: 13px;
}

.cross-tag {
  justify-self: end;
}

.cross-block {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f7fbf7;
  border: 1px dashed #bfe3bf;
}

.cross-title {
  color: #4c7c4c;
  font-size: 12.5px;
  margin-bottom: 8px;
  line-height: 1.5;
}

.cross-modes {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.cross-mode {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #fff;
  font-size: 12px;
  color: #98a2b3;
}

.cross-mode em {
  font-style: normal;
  font-weight: 800;
  color: #3e8e3e;
  font-size: 14px;
}

.cross-mode small {
  color: #98a2b3;
}

.ranking-row.best {
  background: #e9f1fd;
  border-left: 3px solid var(--app-primary, #2563eb);
}

.ranking-row span {
  font-weight: 700;
  color: #98a2b3;
}

.ranking-row strong {
  color: #273444;
}

.ranking-row em {
  font-style: normal;
  font-weight: 800;
  color: var(--app-primary, #2563eb);
}

.ranking-row small {
  color: #98a2b3;
  text-align: right;
}

.empty-text {
  color: #98a2b3;
  font-size: 13px;
  padding: 4px 0;
}

.run-col {
  margin-bottom: 16px;
}

.run-note {
  color: #98a2b3;
  font-size: 12.5px;
  font-weight: 400;
}

.mini-balls {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}

.mini-ball {
  width: 22px;
  height: 22px;
  display: inline-grid;
  place-items: center;
  border-radius: 999px;
  background: #eef2f7;
  color: #273444;
  font-size: 12px;
  font-weight: 700;
}

.mini-ball.hit-ball {
  background: #d9464b;
  color: #fff;
}

:deep(.run-table .el-table__cell) {
  padding: 7px 0;
}

:deep(.run-table tr.hit-row td.el-table__cell) {
  background: #fef0f0;
}
</style>
