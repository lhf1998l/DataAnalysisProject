<template>
  <div class="actual-failure">
    <el-card shadow="hover" class="controls-card">
      <div class="controls-row">
        <div class="control-field">
          <span class="control-label">关键字</span>
          <el-input
            v-model.trim="keyword"
            clearable
            placeholder="期号 / 推荐规则 / 实际下注规则"
            class="keyword-input"
            @keyup.enter="query(true)"
            @clear="query(true)"
          />
        </div>
        <div class="control-field">
          <span class="control-label">日期区间</span>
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
          <span class="control-label">规则策略</span>
          <el-select v-model="strategy" class="strategy-select" @change="query(true)">
            <el-option label="全部" value="" />
            <el-option v-for="s in STRATEGIES" :key="s" :label="s" :value="s" />
          </el-select>
        </div>
        <el-button type="primary" :loading="loading" @click="query(true)">查询</el-button>
        <el-button :disabled="loading" @click="reset">重置</el-button>
        <div class="toolbar-spacer"></div>
        <el-button type="primary" plain :icon="Plus" @click="openCreate">新增记录</el-button>
      </div>
    </el-card>

    <el-card shadow="hover" class="table-card">
      <template #header>
        <div class="card-header">
          <div>
            <span>实际失败记录</span>
            <div class="run-note">{{ note }}</div>
          </div>
        </div>
      </template>

      <div v-if="!rows.length" class="empty-text">
        {{ loading ? '查询中…' : '暂无记录，点右上角「新增记录」开始录入。' }}
      </div>
      <template v-else>
        <el-table v-loading="loading" :data="rows" size="small" class="run-table" max-height="560">
          <el-table-column label="日期" width="122" align="center">
            <template #default="{ row }">{{ formatDate(row.record_date) }}</template>
          </el-table-column>
          <el-table-column label="期号" width="150" align="center" prop="issue_no" />
          <el-table-column label="规则策略" width="96" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.rule_strategy" size="small" effect="plain" class="strategy-tag">
                {{ row.rule_strategy }}
              </el-tag>
              <span v-else class="empty-text-inline">—</span>
            </template>
          </el-table-column>
          <el-table-column label="推荐规则" min-width="200" prop="recommended_rule" />
          <el-table-column label="实际下注规则" min-width="220" prop="actual_rule" />
          <el-table-column label="操作" width="140" align="center" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
              <el-button link type="danger" size="small" @click="removeRow(row)">删除</el-button>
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

    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? '编辑失败记录' : '新增失败记录'"
      width="600px"
      :close-on-click-modal="false"
      @closed="resetForm"
    >
      <el-form ref="formRef" :model="form" :rules="rules" label-width="116px">
        <el-form-item label="日期" prop="record_date">
          <el-date-picker
            v-model="form.record_date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择日期"
            class="form-date"
          />
        </el-form-item>
        <el-form-item label="期号" prop="issue_no">
          <el-input v-model.trim="form.issue_no" placeholder="如 20261015540" />
        </el-form-item>
        <el-form-item label="规则策略" prop="rule_strategy">
          <el-select v-model="form.rule_strategy" placeholder="选择规则策略" class="form-strategy">
            <el-option v-for="s in STRATEGIES" :key="s" :label="s" :value="s" />
          </el-select>
        </el-form-item>
        <el-form-item label="推荐规则" prop="recommended_rule">
          <el-input
            v-model="form.recommended_rule"
            type="textarea"
            :rows="3"
            maxlength="500"
            show-word-limit
            placeholder="系统推荐的名次 / 号码 / 追号方式"
          />
        </el-form-item>
        <el-form-item label="实际下注规则" prop="actual_rule">
          <el-input
            v-model="form.actual_rule"
            type="textarea"
            :rows="3"
            maxlength="500"
            show-word-limit
            placeholder="实际下注的名次 / 号码 / 追号方式"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import axios from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'

const LIST_URL = '/analyzer/api/failure/list'
const CREATE_URL = '/analyzer/api/failure/create'
const UPDATE_URL = '/analyzer/api/failure/update'
const DELETE_URL = '/analyzer/api/failure/delete'

const keyword = ref('')
const dateRange = ref(null)
const strategy = ref('')
const page = ref(1)
const size = ref(20)
const rows = ref([])
const total = ref(0)
const loading = ref(false)
const errorText = ref('')
const isMobile = ref(typeof window !== 'undefined' ? window.innerWidth <= 768 : false)

const STRATEGIES = ['一同', '二同', '三同']

const dialogVisible = ref(false)
const saving = ref(false)
const editingId = ref(null)
const formRef = ref(null)
const emptyForm = () => ({ record_date: '', issue_no: '', rule_strategy: '', recommended_rule: '', actual_rule: '' })
const form = ref(emptyForm())

const rules = {
  record_date: [{ required: true, message: '请选择日期', trigger: 'change' }],
  issue_no: [
    { required: true, message: '请输入期号', trigger: 'blur' },
    { pattern: /^\d{8,16}$/, message: '期号应为 8~16 位数字', trigger: 'blur' },
  ],
  rule_strategy: [{ required: true, message: '请选择规则策略', trigger: 'change' }],
  recommended_rule: [{ required: true, message: '请填写推荐规则', trigger: 'blur' }],
  actual_rule: [{ required: true, message: '请填写实际下注规则', trigger: 'blur' }],
}

const note = computed(() => {
  if (loading.value) return '查询中…'
  if (errorText.value) return errorText.value
  return `共 ${total.value.toLocaleString('zh-CN')} 条，第 ${page.value} 页，每页 ${size.value} 条。`
})

function formatDate(value) {
  if (!value || String(value).length !== 8) return value || ''
  const text = String(value)
  return `${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6)}`
}

function errorDetail(error) {
  return (
    (error.response && error.response.data && (error.response.data.detail || error.response.data.error)) ||
    error.message
  )
}

function buildParams() {
  const params = { page: page.value, size: size.value }
  if (keyword.value) params.keyword = keyword.value
  if (strategy.value) params.rule_strategy = strategy.value
  if (dateRange.value && dateRange.value.length === 2) {
    params.date_from = dateRange.value[0].replace(/-/g, '')
    params.date_to = dateRange.value[1].replace(/-/g, '')
  }
  return params
}

async function query(resetPage = false) {
  if (resetPage) page.value = 1
  loading.value = true
  errorText.value = ''
  try {
    const { data } = await axios.get(LIST_URL, { params: buildParams() })
    rows.value = data.rows || []
    total.value = data.total ?? data.count ?? 0
  } catch (error) {
    rows.value = []
    total.value = 0
    errorText.value = errorDetail(error)
  } finally {
    loading.value = false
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
  keyword.value = ''
  dateRange.value = null
  strategy.value = ''
  query(true)
}

function resetForm() {
  form.value = emptyForm()
  editingId.value = null
  if (formRef.value) formRef.value.clearValidate()
}

function openCreate() {
  resetForm()
  form.value.record_date = new Date().toISOString().slice(0, 10)
  dialogVisible.value = true
}

function openEdit(row) {
  resetForm()
  editingId.value = row.id
  form.value = {
    record_date: formatDate(row.record_date),
    issue_no: row.issue_no,
    rule_strategy: row.rule_strategy || '',
    recommended_rule: row.recommended_rule,
    actual_rule: row.actual_rule,
  }
  dialogVisible.value = true
}

async function submit() {
  if (!formRef.value) return
  try {
    await formRef.value.validate()
  } catch {
    return
  }
  saving.value = true
  try {
    const payload = { ...form.value }
    if (editingId.value) {
      const { data } = await axios.post(UPDATE_URL, { id: editingId.value, ...payload })
      ElMessage.success(`已更新记录 #${data.id}`)
    } else {
      const { data } = await axios.post(CREATE_URL, payload)
      ElMessage.success(`已新增记录 #${data.id}`)
    }
    dialogVisible.value = false
    await query()
  } catch (error) {
    ElMessage.error(errorDetail(error))
  } finally {
    saving.value = false
  }
}

async function removeRow(row) {
  try {
    await ElMessageBox.confirm(
      `确认删除 ${formatDate(row.record_date)} · ${row.issue_no} 这条记录？删除后不可恢复。`,
      '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  try {
    const { data } = await axios.post(DELETE_URL, { ids: [row.id] })
    ElMessage.success(`已删除 ${data.deleted} 条`)
    if (rows.value.length === 1 && page.value > 1) page.value -= 1
    await query()
  } catch (error) {
    ElMessage.error(errorDetail(error))
  }
}

onMounted(() => query(true))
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

.keyword-input {
  width: 280px;
}

.range-picker {
  width: 250px;
}

.strategy-select {
  width: 96px;
}

.strategy-tag {
  width: 52px;
  justify-content: center;
}

.empty-text-inline {
  color: #c0c6d2;
}

.form-strategy {
  width: 200px;
}

.toolbar-spacer {
  flex: 1 1 auto;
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

.form-date {
  width: 100%;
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

:deep(.run-table .cell) {
  word-break: break-word;
}

@media (max-width: 768px) {
  .keyword-input,
  .range-picker {
    width: 100%;
  }

  .control-field {
    width: 100%;
  }

  .toolbar-spacer {
    display: none;
  }
}
</style>
