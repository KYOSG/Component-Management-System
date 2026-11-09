<script setup>
import { onMounted, reactive, ref } from 'vue'
import http, { reportRequestError } from '../api'

const loading = ref(false)
const rows = ref([])
const total = ref(0)
const range = ref([])
const filters = reactive({
  page: 1,
  page_size: 20,
  q: '',
})

function pad(number) {
  return String(number).padStart(2, '0')
}

// 后端存 UTC，这里按本地时间显示到秒
function formatTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

function itemTitle(row) {
  return row.item_mpn || row.item_name || row.item_lcsc_code || '—'
}

function itemSub(row) {
  const parts = []
  if (row.item_mpn && row.item_name) parts.push(row.item_name)
  if (row.item_lcsc_code) parts.push(row.item_lcsc_code)
  return parts.join(' · ')
}

async function load() {
  loading.value = true
  try {
    const params = { ...filters }
    if (range.value && range.value.length === 2) {
      params.start_date = range.value[0]
      params.end_date = range.value[1]
    }
    const { data } = await http.get('/consumption', { params })
    rows.value = data.records
    total.value = data.total
  } catch (error) {
    reportRequestError(error)
  } finally {
    loading.value = false
  }
}

function search() {
  filters.page = 1
  load()
}

function reset() {
  filters.q = ''
  range.value = []
  search()
}

onMounted(load)
</script>

<template>
  <div class="page-card">
    <div class="search-row">
      <el-date-picker
        v-model="range"
        type="daterange"
        value-format="YYYY-MM-DD"
        range-separator="至"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
        @change="search"
      />
      <el-input
        v-model="filters.q"
        class="search-input"
        clearable
        placeholder="搜索型号、名称、编号或 BOM"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button type="primary" icon="Search" @click="search">搜索</el-button>
      <el-button icon="RefreshLeft" @click="reset">重置</el-button>
    </div>
    <div class="toolbar">
      <span class="muted">共 {{ total }} 条出库记录</span>
    </div>
    <el-table v-loading="loading" :data="rows" row-key="id" table-layout="auto">
      <el-table-column label="出库时间" align="center" header-align="center" min-width="180">
        <template #default="{ row }">
          <span class="mono">{{ formatTime(row.created_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="物料" align="center" header-align="center" min-width="220">
        <template #default="{ row }">
          <div>
            <strong>{{ itemTitle(row) }}</strong>
            <el-tag v-if="row.item_id == null" size="small" type="info" effect="plain" class="gone-tag">已删除</el-tag>
          </div>
          <div v-if="itemSub(row)" class="muted small">{{ itemSub(row) }}</div>
        </template>
      </el-table-column>
      <el-table-column label="出库数量" align="center" header-align="center">
        <template #default="{ row }">
          <span class="qty">{{ row.quantity }}</span>
        </template>
      </el-table-column>
      <el-table-column label="来源" align="center" header-align="center" min-width="160">
        <template #default="{ row }">
          <template v-if="row.project_name">
            <span>{{ row.project_name }}</span>
            <el-tag v-if="row.project_id == null" size="small" type="info" effect="plain" class="gone-tag">已删除</el-tag>
          </template>
          <span v-else class="muted">手动出库</span>
        </template>
      </el-table-column>
      <el-table-column label="备注" align="center" header-align="center" min-width="120">
        <template #default="{ row }">{{ row.note || '—' }}</template>
      </el-table-column>
      <template #empty>
        <el-empty description="还没有出库记录" />
      </template>
    </el-table>
    <div v-if="total > filters.page_size" class="table-pager">
      <el-pagination
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        background
        layout="prev, pager, next"
        :total="total"
        @current-change="load"
      />
    </div>
  </div>
</template>

<style scoped>
.search-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-bottom: 16px;
}

.search-input {
  width: 280px;
}

.small {
  font-size: 12px;
}

.qty {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}

.gone-tag {
  margin-left: 6px;
}

.table-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>
