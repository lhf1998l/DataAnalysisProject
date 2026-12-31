<template>
  <div class="monthly-rebuild">
    <el-card shadow="hover" class="controls-card">
      <div class="controls-row">
        <div class="control-field">
          <span class="control-label">目标月份</span>
          <el-date-picker
            v-model="selectedMonth"
            type="month"
            value-format="YYYY-MM"
            placeholder="选择月份"
            :clearable="false"
            :disabled-date="disableFutureMonth"
            class="month-picker"
          />
        </div>

        <div class="control-field">
          <span class="control-label">数据口径</span>
          <el-radio-group v-model="scope" size="default" :disabled="running">
            <el-radio-button value="standard">库内口径 1280 期/天</el-radio-button>
            <el-radio-button value="full">全天 1440 期/天</el-radio-button>
          </el-radio-group>
        </div>

        <div class="control-field">
          <span class="control-label">写入目标</span>
          <el-select v-model="mode" class="mode-select" :disabled="running">
            <el-option label="两张表都写（底表 + 变动规则分析）" value="both" />
            <el-option label="只写 lottery_record（开奖底表）" value="records" />
            <el-option label="只写 dynamic_analysis_record（变动规则分析）" value="analysis" />
          </el-select>
        </div>

        <div class="toolbar-spacer" />

        <el-button type="primary" :icon="RefreshRight" :loading="submitting" :disabled="running" @click="start">
          {{ running ? '执行中…' : '开始按月重建' }}
        </el-button>
      </div>
    </el-card>

    <el-alert
      v-if="errorText"
      :title="errorText"
      type="error"
      show-icon
      :closable="false"
      class="feedback-alert"
    />

    <el-card v-if="job" shadow="hover" class="progress-card">
      <template #header>
        <div class="card-header">
          <span>任务进度 · {{ job.month }} · {{ modeLabel }}</span>
          <el-tag :type="tagType" size="small">{{ stateLabel }}</el-tag>
        </div>
      </template>

      <div class="progress-meta">
        <span>任务 ID：<code>{{ job.id }}</code></span>
        <span v-if="job.current_date">当前日期：{{ job.current_date }}</span>
        <span>成功 {{ job.done }} / {{ job.total }}，失败 {{ job.failed }}</span>
        <span>底表写入 {{ job.rows_total }} 行（新增 {{ job.inserted_total }} / 更新 {{ job.updated_total }}）</span>
      </div>
      <el-progress
        :percentage="percentage"
        :status="progressStatus"
        :stroke-width="14"
        class="progress-bar"
      />

      <el-table :data="job.results || []" size="small" border max-height="420" class="result-table">
        <el-table-column prop="date" label="日期" width="120" />
        <el-table-column prop="rows" label="拉取行数" width="100" align="right" />
        <el-table-column prop="inserted" label="新增" width="90" align="right" />
        <el-table-column prop="updated" label="更新" width="90" align="right" />
        <el-table-column label="分析写入" width="100" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.analysis" type="success" size="small">已完成</el-tag>
            <el-tag v-else-if="row.error" type="danger" size="small">失败</el-tag>
            <span v-else>—</span>
          </template>
        </el-table-column>
        <el-table-column prop="elapsed" label="耗时(s)" width="90" align="right" />
        <el-table-column label="状态">
          <template #default="{ row }">
            <span v-if="row.error" class="err-text">{{ row.error }}</span>
            <span v-else class="ok-text">成功</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card shadow="hover" class="note-card">
      <div class="note-title">说明</div>
      <ul class="note-list">
        <li>按所选月份的每一天依次执行：拉取开奖数据 → 导入 <code>lottery_record</code> → 重算并写入 <code>dynamic_analysis_record</code>（可单独选其中一张表）。</li>
        <li>「库内口径」每天 1280 期（序号 040~1319），与历史库一致；「全天」每天 1440 期（0001~1440）。</li>
        <li>每次 <code>dynamic_analysis_record</code> 写入会先按 <code>source_date</code> 删除该日旧记录，再写入 1~10 名 × 128 规则，重复执行幂等。</li>
        <li>任务在 analyzer 服务后台线程执行，关闭页面不会中断；同一时刻只允许一个按月任务运行。</li>
        <li>如需一次性重建全年，可用 <code>analyzer-service/rebuild_2026.py</code>（支持断点续跑）；本页适合按月增量补数或重算。</li>
      </ul>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { RefreshRight } from '@element-plus/icons-vue'

const RUN_URL = '/analyzer/api/monthly/run'
const STATUS_URL = '/analyzer/api/monthly/status'

const selectedMonth = ref(currentMonth())
const scope = ref('standard')
const mode = ref('both')
const job = ref(null)
const errorText = ref('')
const submitting = ref(false)
let timer = null

function currentMonth() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
}

const running = computed(() => job.value && job.value.state === 'running')
const percentage = computed(() => {
  if (!job.value || !job.value.total) return 0
  return Math.round(((job.value.done + job.value.failed) / job.value.total) * 100)
})
const stateLabel = computed(() => ({
  running: '执行中',
  done: job.value && job.value.failed > 0 ? '已完成（含失败）' : '已完成',
}[job.value?.state] || job.value?.state || ''))
const tagType = computed(() => (job.value?.failed ? 'warning' : job.value?.state === 'done' ? 'success' : 'primary'))
const progressStatus = computed(() => {
  if (!job.value) return undefined
  if (job.value.state !== 'done') return undefined
  return job.value.failed ? 'exception' : 'success'
})
const modeLabel = computed(() => ({
  both: '两张表都写',
  records: '仅 lottery_record',
  analysis: '仅 dynamic_analysis_record',
}[mode.value]))

const disableFutureMonth = (value) => {
  const now = new Date()
  return value.getFullYear() > now.getFullYear() ||
    (value.getFullYear() === now.getFullYear() && value.getMonth() > now.getMonth())
}

function errorDetail(error) {
  return (
    (error.response && error.response.data && (error.response.data.detail || error.response.data.error)) ||
    error.message
  )
}

function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

async function poll(jobId) {
  try {
    const { data } = await axios.get(STATUS_URL, { params: { job_id: jobId }, timeout: 15000 })
    job.value = data
    if (data.state !== 'running') {
      stopPolling()
      if (data.failed) {
        ElMessage.warning(`完成：成功 ${data.done} 天，失败 ${data.failed} 天`)
      } else {
        ElMessage.success(`${data.month} 重建完成：${data.done} 天，底表写入 ${data.rows_total} 行`)
      }
    }
  } catch (error) {
    stopPolling()
    errorText.value = `进度查询失败：${errorDetail(error)}`
  }
}

async function start() {
  submitting.value = true
  errorText.value = ''
  stopPolling()
  try {
    const { data } = await axios.post(RUN_URL, {
      month: selectedMonth.value,
      scope: scope.value,
      mode: mode.value,
    }, { timeout: 20000 })
    const jobId = data.job_id
    const { data: first } = await axios.get(STATUS_URL, { params: { job_id: jobId }, timeout: 15000 })
    job.value = first
    timer = setInterval(() => poll(jobId), 2000)
  } catch (error) {
    errorText.value = `提交失败：${errorDetail(error)}`
  } finally {
    submitting.value = false
  }
}

onBeforeUnmount(stopPolling)
</script>

<style scoped>
.monthly-rebuild {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.controls-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.control-field {
  display: flex;
  align-items: center;
  gap: 8px;
}

.control-label {
  font-size: 13px;
  color: #475569;
  white-space: nowrap;
}

.month-picker {
  width: 145px;
}

.mode-select {
  width: 330px;
}

.toolbar-spacer {
  flex: 1 1 auto;
}

.controls-card,
.progress-card,
.note-card {
  border-radius: 8px;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  color: #1e293b;
}

.progress-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 20px;
  font-size: 13px;
  color: #475569;
  margin-bottom: 12px;
}

.progress-meta code {
  background: #f1f5f9;
  padding: 1px 5px;
  border-radius: 4px;
  color: #2563eb;
}

.progress-bar {
  margin-bottom: 16px;
}

.result-table {
  width: 100%;
}

.err-text {
  color: #dc2626;
}

.ok-text {
  color: #16a34a;
}

.feedback-alert {
  margin-bottom: 0;
}

.note-title {
  font-weight: 600;
  color: #1e293b;
  margin-bottom: 8px;
}

.note-list {
  margin: 0;
  padding-left: 20px;
  font-size: 13px;
  line-height: 1.8;
  color: #475569;
}

.note-list code {
  background: #f1f5f9;
  padding: 1px 5px;
  border-radius: 4px;
  color: #2563eb;
}

@media (max-width: 1200px) {
  .toolbar-spacer {
    flex-basis: 100%;
    height: 0;
  }
}
</style>
