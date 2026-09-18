<template>
  <div class="batch-chase">
    <el-card shadow="hover" class="controls-card">
      <div class="controls-row">
        <div class="control-field">
          <span class="control-label">统计日期</span>
          <el-date-picker
            v-model="date"
            type="date"
            value-format="YYYY-MM-DD"
            :clearable="false"
            class="date-picker"
          />
        </div>
        <div class="control-field">
          <span class="control-label">起始序号</span>
          <el-input-number v-model="seqStart" :min="1" :max="1319" :controls="false" class="seq-input" />
        </div>
        <div class="control-field">
          <span class="control-label">结束序号</span>
          <el-input-number v-model="seqEnd" :min="1" :max="1319" :controls="false" class="seq-input" />
        </div>
        <div class="control-field">
          <span class="control-label">回看范围</span>
          <el-select v-model="lookbackMode" class="lookback-select">
            <el-option label="近两个月" value="recent_2m" />
            <el-option label="近一个月" value="recent_1m" />
            <el-option label="上个月" value="previous_month" />
          </el-select>
        </div>
        <div class="control-field">
          <span class="control-label">追号宽度</span>
          <el-select v-model="topK" class="count-select">
            <el-option v-for="n in [4, 5, 6, 7, 8]" :key="n" :label="`Top${n}`" :value="String(n)" />
          </el-select>
        </div>
        <div class="control-field">
          <span class="control-label">连续期数</span>
          <el-select v-model="chaseCount" class="count-select">
            <el-option v-for="n in [4, 5, 6, 8, 10]" :key="n" :label="`${n} 期`" :value="String(n)" />
          </el-select>
        </div>
        <el-button type="primary" :loading="busy" @click="runBatch">
          {{ busy ? '统计中...' : '开始统计' }}
        </el-button>
      </div>
    </el-card>

    <div class="status-line">
      <span class="summary-text">{{ summary }}</span>
      <span v-if="busy" class="loading-text">{{ progressText }}</span>
    </div>

    <div class="progress-wrap">
      <el-progress
        :percentage="progressPercent"
        :stroke-width="10"
        :show-text="false"
        :status="progressStatus"
        class="progress-bar"
      />
      <span class="progress-text">{{ progressText }}</span>
    </div>

    <el-row :gutter="16" class="overview-row">
      <el-col :xs="24" :md="8">
        <el-card shadow="hover" class="info-card">
          <template #header><span>统计口径</span></template>
          <div v-if="!result" class="empty-text">还没有统计结果。</div>
          <div v-else class="info-list">
            <div v-for="item in metaRows" :key="item.label" class="info-row">
              <strong>{{ item.label }}</strong>
              <span>{{ item.value }}</span>
            </div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :md="8">
        <el-card shadow="hover" class="info-card">
          <template #header><span>结果分布</span></template>
          <div v-if="!result" class="empty-text">还没有统计结果。</div>
          <div v-else class="info-list">
            <div v-for="item in statRows" :key="item.label" class="info-row">
              <strong>{{ item.label }}</strong>
              <span>{{ item.value }}</span>
            </div>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :md="8">
        <el-card shadow="hover" class="info-card">
          <template #header><span>当期推荐名次分布</span></template>
          <div v-if="!result" class="empty-text">还没有统计结果。</div>
          <div v-else class="recommend-grid">
            <div v-for="item in recommendRows" :key="item.position" class="recommend-cell">
              <span>{{ item.position }} 名次</span>
              <strong>{{ item.count }}</strong>
            </div>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="hover" class="table-card">
      <template #header>
        <div class="card-header">
          <div>
            <span>全中 / 全不中 明细</span>
            <div class="run-note">{{ rowsNote }}</div>
          </div>
          <div class="inline-tools">
            <el-select v-model="filter" class="filter-select" size="small">
              <el-option label="全部" value="all" />
              <el-option label="只看全中" value="全中" />
              <el-option label="只看全不中" value="全不中" />
              <el-option label="只看推荐名次" value="recommended" />
            </el-select>
          </div>
        </div>
      </template>

      <div v-if="!result" class="empty-text">还没有统计结果，先选日期点「开始统计」。</div>
      <div v-else-if="!filteredRows.length" class="empty-text">当前筛选条件下没有记录。</div>
      <el-table v-else :data="filteredRows" size="small" class="run-table" max-height="520">
        <el-table-column label="起始期号" width="126" align="center">
          <template #default="{ row }">{{ row.issue_no }}</template>
        </el-table-column>
        <el-table-column label="序号" width="72" align="center">
          <template #default="{ row }">{{ row.seq }}</template>
        </el-table-column>
        <el-table-column label="名次" width="64" align="center">
          <template #default="{ row }">{{ row.position }}</template>
        </el-table-column>
        <el-table-column label="当期推荐名次" width="106" align="center">
          <template #default="{ row }">第 {{ row.recommended_position }} 名</template>
        </el-table-column>
        <el-table-column label="是否推荐名次" width="106" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_recommended ? 'success' : 'info'" effect="plain">
              {{ row.is_recommended ? '是' : '否' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="结果" width="88" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.result === '全中' ? 'danger' : 'info'">
              {{ row.result }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="命中数" width="76" align="center">
          <template #default="{ row }">{{ row.hit_count }}</template>
        </el-table-column>
        <el-table-column :label="`预测的连续 ${chaseCountNum} 期号码`" min-width="330">
          <template #default="{ row }">
            <div class="chase-groups">
              <span v-for="(values, index) in row.predicted" :key="index" class="chase-group">
                <em class="step-no">第{{ index + 1 }}期</em>
                <span v-for="value in values" :key="value" class="mini-ball">{{ value }}</span>
              </span>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import axios from 'axios'

const RUN_URL = '/analyzer/api/batch/run'
const STATUS_URL = '/analyzer/api/batch/status'
const RESULT_URL = '/analyzer/api/batch/result'

const pad = (value) => String(value).padStart(2, '0')
const yesterday = () => {
  const d = new Date(Date.now() - 24 * 3600 * 1000)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

const date = ref(yesterday())
const seqStart = ref(540)
const seqEnd = ref(1200)
const lookbackMode = ref('recent_2m')
const topK = ref('5')
const chaseCount = ref('6')

const busy = ref(false)
const progress = ref(0)
const progressText = ref('待运行')
const progressStatus = ref('')
const summary = ref('选择日期后点击「开始统计」，系统会一次性载入所需历史数据再逐期推进，完成后自动写入数据库。')

const jobId = ref(null)
const result = ref(null)
const filter = ref('all')
const saveFeedback = ref(null)

let pollTimer = null

const topKNum = computed(() => Number(topK.value) || 5)
const chaseCountNum = computed(() => Number(chaseCount.value) || 6)
const progressPercent = computed(() => Math.round(progress.value * 100))

const metaRows = computed(() => {
  const r = result.value
  if (!r) return []
  return [
    { label: '统计日期', value: r.target_date },
    { label: '数据起点', value: r.data_start },
    { label: '载入记录', value: `${r.data_rows.toLocaleString('zh-CN')} 条` },
    { label: '起始序号', value: `${r.seq_start} ~ ${r.seq_end}` },
    { label: '处理窗口', value: `${r.processed_windows} 个（跳过 ${r.skipped_windows}）` },
    { label: '口径', value: `${r.lookback_label} / Top${r.top_k} / 连续 ${r.chase_count} 期` },
    { label: '耗时', value: `载入 ${r.timing.load_seconds}s，合计 ${r.timing.total_seconds}s` },
  ]
})

const statRows = computed(() => {
  const r = result.value
  if (!r) return []
  const pairs = r.processed_windows * 10
  const hit = r.summary['全中'] || 0
  const miss = r.summary['全不中'] || 0
  const expected = ((r.top_k / 10) ** r.chase_count) * 100
  const pct = (n) => (pairs ? ((n / pairs) * 100).toFixed(2) : '0')
  return [
    { label: '窗口 x 名次组合', value: pairs.toLocaleString('zh-CN') },
    { label: `${r.chase_count} 期全中`, value: `${hit}（${pct(hit)}%）` },
    { label: `${r.chase_count} 期全不中`, value: `${miss}（${pct(miss)}%）` },
    { label: '理论单侧概率', value: `${expected.toFixed(2)}%` },
  ]
})

const recommendRows = computed(() => {
  const r = result.value
  if (!r) return []
  const dist = r.summary['推荐名次分布'] || {}
  return Array.from({ length: 10 }, (_, index) => ({
    position: index + 1,
    count: dist[String(index + 1)] || 0,
  }))
})

const filteredRows = computed(() => {
  const rows = (result.value && result.value.rows) || []
  const mode = filter.value
  if (mode === '全中' || mode === '全不中') return rows.filter((row) => row.result === mode)
  if (mode === 'recommended') return rows.filter((row) => row.is_recommended)
  return rows
})

const rowsNote = computed(() => {
  const r = result.value
  if (!r) return `列表只保留「连续 ${chaseCountNum.value} 期全中」与「全不中」的起始期号 + 名次。`
  const total = r.rows.length
  const base = `共 ${total} 条极端记录（全中 ${r.summary['全中']} / 全不中 ${r.summary['全不中']}）。`
  if (!saveFeedback.value) return `${base}统计完成后自动写入 chase_batch_result 表。`
  if (saveFeedback.value.error) return `${base}自动落库失败：${saveFeedback.value.error}`
  return `${base}已自动写入 chase_batch_result ${saveFeedback.value.saved} 行。`
})

function stopPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

function setProgress(ratio, text, status = '') {
  progress.value = Math.max(0, Math.min(1, ratio))
  progressText.value = text
  progressStatus.value = status
}

async function pollStatus() {
  try {
    const { data } = await axios.get(STATUS_URL, { params: { job_id: jobId.value } })

    if (data.state === 'running') {
      setProgress(data.progress, `${Math.round(data.progress * 100)}% · ${data.message}`)
      pollTimer = setTimeout(pollStatus, 600)
      return
    }
    if (data.state === 'error') {
      busy.value = false
      setProgress(0, '失败', 'exception')
      summary.value = `统计失败：${data.error}`
      return
    }

    const { data: resultData } = await axios.get(RESULT_URL, { params: { job_id: jobId.value } })
    busy.value = false
    result.value = resultData.result
    saveFeedback.value = { saved: data.saved || 0, error: data.save_error || null }
    setProgress(1, `完成 · 耗时 ${resultData.result.timing.total_seconds}s`, 'success')
    const saveText = saveFeedback.value.error
      ? `，自动落库失败（${saveFeedback.value.error}）`
      : `，已自动写入 chase_batch_result ${saveFeedback.value.saved} 行`
    summary.value = `${resultData.result.target_date} 统计完成：${seqStart.value}~${seqEnd.value} 共 ${resultData.result.processed_windows} 个起始期号，命中极端结果 ${resultData.result.rows.length} 条${saveText}。`
  } catch (error) {
    busy.value = false
    stopPoll()
    const detail =
      (error.response && error.response.data && (error.response.data.detail || error.response.data.error)) ||
      error.message
    summary.value = detail
  }
}

async function runBatch() {
  stopPoll()
  if (!date.value) {
    summary.value = '请先选择统计日期。'
    return
  }
  busy.value = true
  result.value = null
  filter.value = 'all'
  saveFeedback.value = null
  setProgress(0, '提交中…')
  summary.value = '已提交，正在载入历史数据并逐期推进，完成后自动写入数据库…'

  try {
    const { data } = await axios.post(
      RUN_URL,
      {
        date: date.value.replace(/-/g, ''),
        seq_start: Number(seqStart.value),
        seq_end: Number(seqEnd.value),
        lookback_mode: lookbackMode.value,
        top_k: topKNum.value,
        chase_count: chaseCountNum.value,
      },
      { timeout: 60000 }
    )
    jobId.value = data.job_id
    pollStatus()
  } catch (error) {
    busy.value = false
    setProgress(0, '失败', 'exception')
    const detail =
      (error.response && error.response.data && (error.response.data.detail || error.response.data.error)) ||
      error.message
    summary.value = detail
  }
}

onBeforeUnmount(stopPoll)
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

.date-picker {
  width: 160px;
}

.seq-input {
  width: 110px;
}

.lookback-select {
  width: 150px;
}

.count-select {
  width: 120px;
}

.status-line {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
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

.progress-wrap {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.progress-bar {
  flex: 1;
}

.progress-text {
  min-width: 190px;
  color: #98a2b3;
  font-size: 12.5px;
  text-align: right;
}

.overview-row {
  margin-bottom: 4px;
}

.info-card {
  min-height: 208px;
  margin-bottom: 16px;
}

.info-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.info-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
  padding-bottom: 7px;
  border-bottom: 1px dashed #eef1f6;
}

.info-row strong {
  color: #98a2b3;
  font-weight: 500;
  white-space: nowrap;
}

.info-row span {
  color: #273444;
  font-weight: 600;
  text-align: right;
}

.recommend-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.recommend-cell {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f2f7fd;
  border-left: 3px solid var(--app-primary, #2563eb);
  font-size: 12.5px;
  color: #98a2b3;
}

.recommend-cell strong {
  color: var(--app-primary-deep, #16324f);
  font-size: 15px;
}

.table-card {
  margin-bottom: 16px;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.run-note {
  margin-top: 4px;
  color: #98a2b3;
  font-size: 12.5px;
  font-weight: 400;
}

.inline-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.filter-select {
  width: 150px;
}

.chase-groups {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.chase-group {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.step-no {
  font-style: normal;
  color: #98a2b3;
  font-size: 11.5px;
  white-space: nowrap;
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

.empty-text {
  color: #98a2b3;
  font-size: 13px;
  padding: 6px 0;
}

:deep(.run-table .el-table__cell) {
  padding: 7px 0;
}
</style>
