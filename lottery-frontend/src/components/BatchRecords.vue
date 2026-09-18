<template>
  <div class="batch-records">
    <el-card shadow="hover" class="controls-card">
      <div class="controls-row">
        <div class="control-field">
          <span class="control-label">统计日期区间</span>
          <el-date-picker
            v-model="dateRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="~"
            start-placeholder="起始日期"
            end-placeholder="结束日期"
            class="range-picker"
          />
        </div>
        <div class="control-field">
          <span class="control-label">期号</span>
          <el-input
            v-model.trim="issueNo"
            inputmode="numeric"
            placeholder="期号前缀，如 20260917"
            class="issue-input"
            @keyup.enter="query(true)"
          />
        </div>
        <div class="control-field">
          <span class="control-label">期号后缀</span>
          <el-input
            v-model.trim="issueSuffix"
            inputmode="numeric"
            placeholder="如 540、17540"
            class="issue-input"
            @keyup.enter="query(true)"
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
          <span class="control-label">名次</span>
          <el-select v-model="position" class="narrow-select">
            <el-option label="全部" value="" />
            <el-option v-for="n in 10" :key="n" :label="`第 ${n} 名`" :value="String(n)" />
          </el-select>
        </div>
        <div class="control-field">
          <span class="control-label">结果</span>
          <el-select v-model="resultFilter" class="narrow-select">
            <el-option label="全部" value="" />
            <el-option label="全中" value="全中" />
            <el-option label="全不中" value="全不中" />
          </el-select>
        </div>
        <div class="control-field">
          <span class="control-label">是否推荐名次</span>
          <el-select v-model="recFilter" class="narrow-select">
            <el-option label="全部" value="" />
            <el-option label="是" value="1" />
            <el-option label="否" value="0" />
          </el-select>
        </div>
        <el-button type="primary" :loading="loading" @click="query(true)">查询</el-button>
        <el-button :disabled="loading" @click="reset">重置</el-button>
      </div>
    </el-card>

    <el-row :gutter="16" class="stat-row">
      <el-col :xs="12" :sm="8" :md="4">
        <div class="stat-cell">
          <span>命中记录</span>
          <strong>{{ total.toLocaleString('zh-CN') }}</strong>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="4">
        <div class="stat-cell hit">
          <span>全中</span>
          <strong>{{ summary['全中'] ?? 0 }}</strong>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="4">
        <div class="stat-cell miss">
          <span>全不中</span>
          <strong>{{ summary['全不中'] ?? 0 }}</strong>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="4">
        <div class="stat-cell">
          <span>推荐名次</span>
          <strong>{{ summary['推荐名次'] ?? 0 }}</strong>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="4">
        <div class="stat-cell">
          <span>推荐名次全中 / 全不中</span>
          <strong>{{ summary['推荐名次全中'] ?? 0 }} / {{ summary['推荐名次全不中'] ?? 0 }}</strong>
        </div>
      </el-col>
      <el-col :xs="12" :sm="8" :md="4">
        <div class="stat-cell">
          <span>涉及日期数</span>
          <strong>{{ summary['涉及日期数'] ?? 0 }}</strong>
        </div>
      </el-col>
    </el-row>

    <el-card shadow="hover" class="table-card">
      <template #header>
        <div class="card-header">
          <div>
            <span>已落库记录</span>
            <div class="run-note">{{ note }}</div>
          </div>
        </div>
      </template>

      <div v-if="!rows.length" class="empty-text">
        {{ loading ? '查询中…' : '没有符合条件的记录。' }}
      </div>
      <template v-else>
        <el-table
          v-loading="loading"
          :data="rows"
          size="small"
          class="run-table"
          max-height="560"
          :row-class-name="rowClass"
        >
          <el-table-column label="统计日期" width="104" align="center" prop="target_date" />
          <el-table-column label="起始期号" width="126" align="center" prop="issue_no" />
          <el-table-column label="序号" width="68" align="center" prop="seq_no" />
          <el-table-column label="名次" width="62" align="center" prop="position" />
          <el-table-column label="当期推荐名次" width="104" align="center">
            <template #default="{ row }">第 {{ row.recommended_position }} 名</template>
          </el-table-column>
          <el-table-column label="是否推荐名次" width="104" align="center">
            <template #default="{ row }">
              <el-tag size="small" :type="row.is_recommended ? 'success' : 'info'" effect="plain">
                {{ row.is_recommended ? '是' : '否' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="结果" width="86" align="center">
            <template #default="{ row }">
              <el-tag size="small" :type="row.result === '全中' ? 'danger' : 'info'">{{ row.result }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="命中数" width="72" align="center" prop="hit_count" />
          <el-table-column label="口径" width="188" align="center">
            <template #default="{ row }">
              {{ lookbackLabel(row.lookback_mode) }} / Top{{ row.top_k }} / 连续 {{ row.chase_count }} 期
            </template>
          </el-table-column>
          <el-table-column label="预测号码" min-width="300">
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

        <el-pagination
          class="pager"
          background
          :current-page="page"
          :page-size="size"
          :page-sizes="[20, 50, 100, 200]"
          :total="total"
          :layout="isMobile ? 'prev, pager, next' : 'total, sizes, prev, pager, next, jumper'"
          @current-change="onPageChange"
          @size-change="onSizeChange"
        />
      </template>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import axios from 'axios'

const SAVED_URL = '/analyzer/api/batch/saved'
const LOOKBACK_LABELS = {
  recent_1m: '近一个月',
  recent_2m: '近两个月',
  previous_month: '上个月',
}

const dateRange = ref(null)
const issueNo = ref('')
const issueSuffix = ref('')
const seqStart = ref(null)
const seqEnd = ref(null)
const position = ref('')
const resultFilter = ref('')
const recFilter = ref('')

const page = ref(1)
const size = ref(50)
const rows = ref([])
const total = ref(0)
const summary = ref({})
const loading = ref(false)
const errorText = ref('')
const isMobile = ref(typeof window !== 'undefined' ? window.innerWidth <= 768 : false)

let controller = null

const note = computed(() => {
  if (loading.value) return '查询中…'
  if (errorText.value) return errorText.value
  return `共 ${total.value.toLocaleString('zh-CN')} 条，第 ${page.value} 页，每页 ${size.value} 条。`
})

function lookbackLabel(mode) {
  return LOOKBACK_LABELS[mode] || mode
}

function rowClass({ row }) {
  return row.result === '全中' ? 'hit-row' : ''
}

function buildParams() {
  const params = { page: page.value, size: size.value }
  if (dateRange.value && dateRange.value.length === 2) {
    params.date_start = dateRange.value[0].replace(/-/g, '')
    params.date_end = dateRange.value[1].replace(/-/g, '')
  }
  if (issueNo.value) params.issue_no = issueNo.value
  if (issueSuffix.value) params.issue_suffix = issueSuffix.value
  if (seqStart.value !== null && seqStart.value !== undefined) params.seq_start = seqStart.value
  if (seqEnd.value !== null && seqEnd.value !== undefined) params.seq_end = seqEnd.value
  if (position.value) params.position = position.value
  if (resultFilter.value) params.result = resultFilter.value
  if (recFilter.value !== '') params.is_recommended = recFilter.value
  return params
}

async function query(resetPage = false) {
  if (resetPage) page.value = 1
  if (controller) controller.abort()
  controller = new AbortController()
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await axios.get(SAVED_URL, {
      params: buildParams(),
      signal: controller.signal,
    })
    rows.value = data.rows || []
    total.value = data.total ?? data.count ?? 0
    summary.value = data.summary || {}
  } catch (error) {
    if (!axios.isCancel(error)) {
      rows.value = []
      total.value = 0
      summary.value = {}
      errorText.value =
        (error.response && error.response.data && error.response.data.detail) || error.message
    }
  } finally {
    loading.value = false
    controller = null
  }
}

function onPageChange(next) {
  page.value = next
  query()
}

function onSizeChange(next) {
  size.value = next
  page.value = 1
  query()
}

function reset() {
  dateRange.value = null
  issueNo.value = ''
  issueSuffix.value = ''
  seqStart.value = null
  seqEnd.value = null
  position.value = ''
  resultFilter.value = ''
  recFilter.value = ''
  query(true)
}

onMounted(() => query(true))

onBeforeUnmount(() => {
  if (controller) controller.abort()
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

.range-picker {
  width: 250px;
}

.issue-input {
  width: 170px;
}

.seq-input {
  width: 100px;
}

.narrow-select {
  width: 96px;
}

.stat-row {
  margin-bottom: 4px;
}

.stat-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 12px;
  padding: 12px 14px;
  border-radius: 8px;
  background: #f2f7fd;
  border-left: 3px solid var(--app-primary, #2563eb);
  font-size: 12.5px;
  color: #98a2b3;
}

.stat-cell strong {
  color: var(--app-primary-deep, #16324f);
  font-size: 17px;
}

.stat-cell.hit {
  background: #fdf3f3;
  border-left-color: #d9464b;
}

.stat-cell.hit strong {
  color: #b03a3e;
}

.stat-cell.miss {
  background: #f4f6fa;
  border-left-color: #98a2b3;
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

.pager {
  margin-top: 14px;
  justify-content: flex-end;
}

.empty-text {
  color: #98a2b3;
  font-size: 13px;
  padding: 6px 0;
}

:deep(.run-table .el-table__cell) {
  padding: 7px 0;
}

:deep(.run-table tr.hit-row td.el-table__cell) {
  background: #fef6f6;
}
</style>
