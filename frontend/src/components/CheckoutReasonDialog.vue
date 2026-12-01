<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'

const PRESET_REASONS = ['项目使用', '损耗', '报废', '样品', '借出']

const visible = ref(false)
const title = ref('出库')
const tip = ref('')
const warning = ref('')
const reason = ref('')
let resolver = null

function open(options = {}) {
  title.value = options.title || '出库'
  tip.value = options.tip || ''
  warning.value = options.warning || ''
  reason.value = options.defaultReason || ''
  visible.value = true
  return new Promise((resolve) => {
    resolver = resolve
  })
}

function finish(value) {
  const done = resolver
  resolver = null
  visible.value = false
  if (done) done(value)
}

function confirm() {
  const text = (reason.value || '').trim()
  if (!text) {
    ElMessage.warning('请填写出库原因')
    return
  }
  if (text.length > 255) {
    ElMessage.warning('出库原因过长')
    return
  }
  finish(text)
}

function cancel() {
  finish(null)
}

defineExpose({ open })
</script>

<template>
  <el-dialog v-model="visible" :title="title" width="420px" @closed="cancel">
    <p v-if="tip" class="muted" style="margin-top: 0">{{ tip }}</p>
    <p v-if="warning" style="margin-top: 0; color: #f56c6c; white-space: pre-line">{{ warning }}</p>
    <el-form label-width="72px">
      <el-form-item label="出库原因">
        <el-select
          v-model="reason"
          filterable
          allow-create
          default-first-option
          placeholder="选择或输入出库原因"
          style="width: 100%"
        >
          <el-option v-for="name in PRESET_REASONS" :key="name" :label="name" :value="name" />
        </el-select>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="cancel">取消</el-button>
      <el-button type="primary" @click="confirm">确定出库</el-button>
    </template>
  </el-dialog>
</template>
