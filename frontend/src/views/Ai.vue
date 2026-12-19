<script setup>
import { ref } from 'vue'
import http, { reportRequestError } from '../api'
import { ChatDotRound } from '@element-plus/icons-vue'

const question = ref('')
const inventory = ref(false)
const busy = ref(false)
const messages = ref([])

async function send() {
  const body = { question: question.value.trim(), inventory: inventory.value }
  if (!body.question || busy.value) return
  busy.value = true
  inventory.value = false
  try {
    const { data } = await http.post('/ai/chat', body)
    messages.value.unshift({ ...body, ...data })
    question.value = ''
  } catch (error) {
    reportRequestError(error)
    messages.value.unshift({ ...body, answer: error.response?.status === 401 ? '请重新登录' : '发送失败，请检查配置或网络后重试。' })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="ai">
    <el-card shadow="never">
      <h2><el-icon><ChatDotRound /></el-icon> Ai 问答</h2>
      <p>每次提问独立发送，不附带历史对话。</p>
      <el-input v-model="question" type="textarea" :rows="4" maxlength="2000" show-word-limit
        :disabled="busy" placeholder="例如：推荐一款 40V、3A、SMA 封装的肖特基替代器件" @keydown.ctrl.enter.prevent="send" />
      <div class="actions">
        <el-checkbox v-model="inventory" :disabled="busy">本次查询我的全库</el-checkbox>
        <el-button type="primary" :loading="busy" :disabled="!question.trim()" @click="send">发送</el-button>
      </div>
      <small>{{ inventory ? '将向已配置的模型发送最多 8 条相关候选的型号、物料描述及库存等信息。' : '仅向已配置的模型发送本次问题。' }}</small>
    </el-card>
    <div aria-live="polite">
      <el-card v-for="(entry, i) in messages" :key="messages.length - i" shadow="never">
        <el-tag>{{ entry.inventory ? '全库检索' : '普通问答' }}</el-tag>
        <h3>{{ entry.question }}</h3>
        <div class="answer">{{ entry.answer }}</div>
        <template v-if="entry.candidates?.length">
          <h3>库内候选 · 仅供核对，不能直接认定可替换</h3>
          <article v-for="part in entry.candidates" :key="part.id">
            <strong>#{{ part.id }} · {{ part.mpn || '型号缺失' }} {{ part.code }}</strong>
            <div>{{ part.name }} {{ part.category }} · {{ part.footprint || '封装未知' }} · 库存 {{ part.quantity }}</div>
            <div>{{ part.params || '暂无物料描述' }}</div>
            <small>{{ part.risk }}</small>
          </article>
        </template>
      </el-card>
    </div>
  </section>
</template>

<style scoped>
.ai { max-width: 920px; margin: auto; overflow-wrap: anywhere; line-height: 1.65; }
.el-card { margin-bottom: 16px; }
h2, .actions { display: flex; align-items: center; gap: 10px; margin: 0; }
.actions { justify-content: space-between; margin: 12px 0 4px; flex-wrap: wrap; }
p, small { color: var(--el-text-color-secondary); }
.answer { white-space: pre-wrap; }
article { padding: 12px 0; border-top: 1px solid var(--el-border-color); }
article small { color: var(--el-color-warning-dark-2); }
</style>
