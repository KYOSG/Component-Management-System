<script setup>
import { onMounted, reactive, ref } from 'vue'
import http, { reportRequestError } from '../api'
import StockUndo from '../components/StockUndo.vue'

const loading = ref(false)
const rows = ref([])
const total = ref(0)
const range = ref([])
const filters = reactive({
  page: 1,
  page_size: 20,
  q: '',
})

const KIND_LABELS = {
  checkout_batch: '一键出库',
  checkout_line: '单行出库',
  checkout_cell: '单格出库',
}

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

function kindLabel(row) {
  if (row.kind !== 'group') return '出库'
  return KIND_LABELS[row.group_kind] || '出库'
}

function itemTitle(item) {
  return item.item_mpn || item.item_name || item.item_lcsc_code || '—'
}

function itemSub(item) {
  const parts = []
  if (item.item_mpn && item.item_name) parts.push(item.item_name)
  if (item.item_lcsc_code) parts.push(item.item_lcsc_code)
  return parts.join(' · ')
}

// 单条（非组）记录直接展示唯一物料；组记录在展开行里展示物料列表
function singleItem(row) {
  return row.items && row.items.length ? row.items[0] : null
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

function rowKey(row) {
  return row.kind === 'group' ? `g${row.group_id}` : `s${row.items[0]?.id}`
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
        placeholder="搜索型号、名称、编号、BOM 或原因"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button type="primary" icon="Search" @click="search">搜索</el-button>
      <el-button icon="RefreshLeft" @click="reset">重置</el-button>
    </div>
    <div class="toolbar">
      <span class="muted">共 {{ total }} 条出库记录</span>
    </div>
    <el-table v-loading="loading" :data="rows" :row-key="rowKey" table-layout="auto">
      <el-table-column type="expand">
        <template #default="{ row }">
          <div class="expand-box">
            <el-table :data="row.items" size="small" :show-header="true">
              <el-table-column label="物料" min-width="220">
                <template #default="scope">
                  <div>
                    <strong>{{ itemTitle(scope.row) }}</strong>
                    <el-tag v-if="scope.row.item_id == null" size="small" type="info" effect="plain" class="gone-tag">已删除</el-tag>
                  </div>
                  <div v-if="itemSub(scope.row)" class="muted small">{{ itemSub(scope.row) }}</div>
                </template>
              </el-table-column>
              <el-table-column label="数量" align="center" width="100">
                <template #default="scope"><span class="qty">{{ scope.row.quantity }}</span></template>
              </el-table-column>
              <el-table-column label="备注" min-width="120">
                <template #default="scope">{{ scope.row.note || '—' }}</template>
              </el-table-column>
            </el-table>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="出库时间" align="center" header-align="center" min-width="180">
        <template #default="{ row }">
          <span class="mono">{{ formatTime(row.created_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="类型" align="center" header-align="center" width="110">
        <template #default="{ row }">
          <el-tag size="small" :type="row.kind === 'group' ? 'warning' : 'info'" effect="plain">{{ kindLabel(row) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="物料" align="center" header-align="center" min-width="220">
        <template #default="{ row }">
          <template v-if="row.kind === 'group'">
            <span>共 {{ row.item_count }} 种物料</span>
          </template>
          <template v-else-if="singleItem(row)">
            <div>
              <strong>{{ itemTitle(singleItem(row)) }}</strong>
              <el-tag v-if="singleItem(row).item_id == null" size="small" type="info" effect="plain" class="gone-tag">已删除</el-tag>
            </div>
            <div v-if="itemSub(singleItem(row))" class="muted small">{{ itemSub(singleItem(row)) }}</div>
          </template>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column label="出库数量" align="center" header-align="center">
        <template #default="{ row }">
          <span class="qty">{{ row.quantity }}</span>
        </template>
      </el-table-column>
      <el-table-column label="原因" align="center" header-align="center" min-width="120">
        <template #default="{ row }">{{ row.reason || '—' }}</template>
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
      <el-table-column label="操作" width="110" align="center" fixed="right">
        <template #default="{ row }"><StockUndo :row="row" @undone="load" /></template>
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

.expand-box {
  padding: 8px 32px;
}

.table-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>
