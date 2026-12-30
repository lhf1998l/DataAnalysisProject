<template>
  <div class="daily-fetch">
    <el-card shadow="hover" class="controls-card">
      <div class="controls-row">
        <div class="control-field">
          <span class="control-label">开奖日期</span>
          <el-date-picker
            v-model="selectedDate"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择日期"
            :clearable="false"
            :disabled-date="disableFutureDate"
            class="date-picker"
          />
        </div>

        <div class="control-field">
          <span class="control-label">数据口径</span>
          <el-radio-group v-model="scope" size="default">
            <el-radio-button value="full">全天 1440 期</el-radio-button>
            <el-radio-button value="standard">库内口径 1280 期（040~1319）</el-radio-button>
          </el-radio-group>
        </div>

        <div class="toolbar-spacer" />

        <el-button :icon="View" :loading="previewing" :disabled="busy" @click="preview">预览</el-button>
        <el-button type="primary" plain :icon="Download" :loading="downloading" :disabled="busy" @click="downloadXls">
          下载 XLS
        </el-button>
        <el-button type="success" :icon="Upload" :loading="importing" :disabled="busy" @click="downloadAndImport">
          下载并导入数据库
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

    <el-row :gutter="16" class="info-row">
      <el-col :span="12">
        <el-card shadow="hover" class="info-card">
          <template #header>
            <div class="card-header">
              <span>数据预览</span>
              <el-tag v-if="previewData" type="success" size="small">
                {{ previewData.total }} 期
              </el-tag>
            </div>
          </template>
          <div v-if="previewData" class="preview-body">
            <div class="preview-line">
              <span class="preview-key">日期 / 口径</span>
              <span>{{ previewData.date }} · {{ scopeLabel }}</span>
            </div>
            <div class="preview-line">
              <span class="preview-key">首期</span>
              <span>{{ previewData.first_issue }} — {{ previewData.first_code }}</span>
            </div>
            <div class="preview-line">
              <span class="preview-key">末期</span>
              <span>{{ previewData.last_issue }} — {{ previewData.last_code }}</span>
            </div>
          </div>
          <el-empty v-else description="点击「预览」或「下载」查看数据概况" :image-size="60" />
        </el-card>
      </el-col>

      <el-col :span="12">
        <el-card shadow="hover" class="info-card">
          <template #header>
            <div class="card-header"><span>导入结果</span></div>
          </template>
          <div v-if="importResult" class="result-body">
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="总行数">{{ importResult.totalRows }}</el-descriptions-item>
              <el-descriptions-item label="新增">{{ importResult.insertedCount }}</el-descriptions-item>
              <el-descriptions-item label="更新">{{ importResult.updatedCount }}</el-descriptions-item>
              <el-descriptions-item label="跳过">{{ importResult.skippedCount }}</el-descriptions-item>
            </el-descriptions>
            <el-alert
              v-if="importResult.errorMessages && importResult.errorMessages.length"
              :title="`导入异常：${importResult.errorMessages.slice(0, 3).join('；')}`"
              type="warning"
              show-icon
              :closable="false"
              class="result-warning"
            />
          </div>
          <el-empty v-else description="点击「下载并导入数据库」调用现有 /api/lottery/import 接口" :image-size="60" />
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="hover" class="note-card">
      <div class="note-title">说明</div>
      <ul class="note-list">
        <li>数据源：<code>m.366829.com:8760</code> 大发PK10 开奖历史接口，按日期拉取，不依赖无头浏览器。</li>
        <li>下载文件为 Excel 2003 XML（<code>.xls</code>），三列 <code>ID / 期号 / 开奖号</code>，与现有导入模板及 <code>/api/lottery/import</code> 完全一致。</li>
        <li>期号规则：序号 &lt; 1000 输出 11 位（如 <code>20261229040</code>），序号 ≥ 1000 输出 12 位（如 <code>202612291000</code>），与历史库保持一致。</li>
        <li>「全天 1440 期」包含 0001~0039 与 1320~1440 两段历史库未收录的序号；如需与既有统计口径严格一致，选「库内口径 1280 期」。</li>
        <li>「下载并导入数据库」先生成 XLS，再以 multipart/form-data 提交到现有导入接口，重复期号将按 <code>ON DUPLICATE KEY UPDATE</code> 覆盖更新。</li>
      </ul>
    </el-card>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import axios from 'axios'
import { ElMessage } from 'element-plus'
import { Download, Upload, View } from '@element-plus/icons-vue'

const EXPORT_URL = '/analyzer/api/daily/export'
const PREVIEW_URL = '/analyzer/api/daily/preview'
const IMPORT_URL = '/api/lottery/import'

const today = () => {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

const selectedDate = ref(today())
const scope = ref('full')
const previewData = ref(null)
const importResult = ref(null)
const errorText = ref('')
const previewing = ref(false)
const downloading = ref(false)
const importing = ref(false)

const busy = computed(() => previewing.value || downloading.value || importing.value)
const scopeLabel = computed(() => (scope.value === 'standard' ? '库内口径 1280 期' : '全天 1440 期'))

const disableFutureDate = (value) => value.getTime() > Date.now()

function params() {
  return { date: selectedDate.value, scope: scope.value }
}

function filename() {
  return `df_pk10_${selectedDate.value.replaceAll('-', '')}.xls`
}

function errorDetail(error) {
  return (
    (error.response && error.response.data && (error.response.data.detail || error.response.data.error || error.response.data.message)) ||
    error.message
  )
}

function triggerDownload(blob, name) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function fetchXlsBlob() {
  const response = await axios.get(EXPORT_URL, {
    params: params(),
    responseType: 'blob',
    timeout: 120000,
  })
  return response.data
}

async function preview() {
  previewing.value = true
  errorText.value = ''
  try {
    const { data } = await axios.get(PREVIEW_URL, { params: params(), timeout: 120000 })
    previewData.value = data
  } catch (error) {
    previewData.value = null
    errorText.value = `预览失败：${errorDetail(error)}`
  } finally {
    previewing.value = false
  }
}

async function downloadXls() {
  downloading.value = true
  errorText.value = ''
  try {
    const blob = await fetchXlsBlob()
    triggerDownload(blob, filename())
    const count = Number(blob.size > 0 ? (previewData.value && previewData.value.total) || '' : 0) || ''
    ElMessage.success(`已下载 ${filename()}${count ? `（${count} 期）` : ''}`)
  } catch (error) {
    errorText.value = `下载失败：${errorDetail(error)}`
  } finally {
    downloading.value = false
  }
}

async function downloadAndImport() {
  importing.value = true
  errorText.value = ''
  try {
    const blob = await fetchXlsBlob()
    const form = new FormData()
    form.append('file', blob, filename())
    const { data } = await axios.post(IMPORT_URL, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
    importResult.value = data && data.data ? data.data : data
    const inserted = importResult.value.insertedCount ?? 0
    const updated = importResult.value.updatedCount ?? 0
    ElMessage.success(`导入完成：新增 ${inserted} 行，更新 ${updated} 行`)
  } catch (error) {
    errorText.value = `导入失败：${errorDetail(error)}`
  } finally {
    importing.value = false
  }
}
</script>

<style scoped>
.daily-fetch {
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

.date-picker {
  width: 165px;
}

.toolbar-spacer {
  flex: 1 1 auto;
}

.info-row {
  margin: 0;
}

.info-card,
.controls-card,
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

.preview-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 13px;
  color: #334155;
}

.preview-line {
  display: flex;
  gap: 12px;
}

.preview-key {
  min-width: 84px;
  color: #64748b;
}

.result-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.result-warning {
  margin-top: 2px;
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

@media (max-width: 900px) {
  .toolbar-spacer {
    flex-basis: 100%;
    height: 0;
  }
}
</style>
