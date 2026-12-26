<script setup>
import { onMounted, reactive, ref } from 'vue'
import http, { reportRequestError } from '../api'
import StockUndo from '../components/StockUndo.vue'

const loading = ref(false)
const rows = ref([])
const total = ref(0)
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

function itemTitle(item) {
  return item.item_mpn || item.item_name || item.item_lcsc_code || '—'
}

function itemSub(item) {
  const parts = []
  if (item.item_mpn && item.item_name) parts.push(item.item_name)
  if (item.item_lcsc_code) parts.push(item.item_lcsc_code)
  return parts.join(' · ')
}

async function load() {
  loading.value = true
  try {
    const { data } = await http.get('/items/order-logs', { params: { ...filters } })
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
  search()
}

onMounted(load)
</script>

<template>
  <div class="page-card">
    <div class="search-row">
      <el-input
        v-model="filters.q"
        class="search-input"
        clearable
        placeholder="搜索订单号或备注"
        @keyup.enter="search"
        @clear="search"
      />
      <el-button type="primary" icon="Search" @click="search">搜索</el-button>
      <el-button icon="RefreshLeft" @click="reset">重置</el-button>
    </div>
    <div class="toolbar">
      <span class="muted">共 {{ total }} 条导入记录</span>
    </div>
    <el-table v-loading="loading" :data="rows" row-key="group_id" table-layout="auto">
      <el-table-column type="expand">
        <template #default="{ row }">
          <div class="expand-box">
            <el-table :data="row.items" size="small">
              <el-table-column label="物料" min-width="220">
                <template #default="scope">
                  <div>
                    <strong>{{ itemTitle(scope.row) }}</strong>
                    <el-tag v-if="scope.row.item_id == null" size="small" type="info" effect="plain" class="gone-tag">已删除</el-tag>
                  </div>
                  <div v-if="itemSub(scope.row)" class="muted small">{{ itemSub(scope.row) }}</div>
                </template>
              </el-table-column>
              <el-table-column label="入库数量" align="center" width="110">
                <template #default="scope"><span class="qty">{{ scope.row.quantity }}</span></template>
              </el-table-column>
              <el-table-column label="备注" min-width="120">
                <template #default="scope">{{ scope.row.note || '—' }}</template>
              </el-table-column>
            </el-table>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="导入时间" align="center" header-align="center" min-width="180">
        <template #default="{ row }">
          <span class="mono">{{ formatTime(row.created_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="订单号" align="center" header-align="center" min-width="160">
        <template #default="{ row }"><span class="mono">{{ row.order_no || '—' }}</span></template>
      </el-table-column>
      <el-table-column label="物料种类" align="center" header-align="center" width="110">
        <template #default="{ row }">{{ row.item_count }}</template>
      </el-table-column>
      <el-table-column label="入库总数" align="center" header-align="center" width="110">
        <template #default="{ row }"><span class="qty">{{ row.quantity_total }}</span></template>
      </el-table-column>
      <el-table-column label="备注" align="center" header-align="center" min-width="220">
        <template #default="{ row }">{{ row.note || '—' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="110" align="center" fixed="right">
        <template #default="{ row }"><StockUndo :row="row" order @undone="load" /></template>
      </el-table-column>
      <template #empty>
        <el-empty description="还没有订单导入记录" />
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
