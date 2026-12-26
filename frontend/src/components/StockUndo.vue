<script setup>
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import http, { reportRequestError } from '../api'

const props = defineProps({
  row: { type: Object, required: true },
  order: Boolean,
})
const emit = defineEmits(['undone'])
const busy = ref(false)

async function undo() {
  const { order, row } = props
  const title = order ? '撤销导入' : '撤销出库'
  const message = order
    ? `将从当前库存扣回本次导入的 ${row.quantity_total} 个物料，保留新建的物料资料。任一物料库存不足将取消整批操作。`
    : `将整条记录消耗的 ${row.quantity} 个物料补回未装盒库存，不恢复原存放位置。`
  const path = order
    ? `/items/order-logs/${row.group_id}/undo`
    : `/consumption/${row.kind}/${row.group_id ?? row.items[0].id}/undo`
  busy.value = true
  try {
    await ElMessageBox.confirm(message, title, {
      type: 'warning', confirmButtonText: '确认撤销', cancelButtonText: '取消',
    })
    await http.post(path)
    ElMessage.success(`${title}成功`)
    emit('undone')
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') reportRequestError(error)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-tag v-if="row.undone" type="info" size="small">已撤销</el-tag>
  <span v-else-if="!row.items.length || row.items.some(item => !item.item_id)" class="muted">无法撤销</span>
  <el-button v-else link type="danger" :loading="busy" @click="undo">{{ order ? '撤销导入' : '撤销出库' }}</el-button>
</template>
