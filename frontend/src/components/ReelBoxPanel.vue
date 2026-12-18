<script setup>
import { money } from '../format'
import { catalogState, filledSpecs } from '../specCatalog'

const props = defineProps({
  box: { type: Object, required: true },
  highlights: { type: Object, default: () => ({}) },
})
defineEmits(['select', 'transfer', 'checkout'])

function marks(slot) {
  return props.highlights[slot.item?.id] || []
}

function specs(slot) {
  void catalogState.categories
  return filledSpecs(slot.item)
}
</script>

<template>
  <div class="reels">
    <p v-if="!box.reel_slots?.length" class="muted">这个料卷盒还没有槽位，编辑物料盒并填写最大卷数。</p>
    <article v-for="slot in box.reel_slots" :key="slot.slot_index" class="reel-card"
      :class="{ occupied: !!slot.item, dimmed: slot.dimmed, hit: marks(slot).length }">
      <button type="button" class="reel-face" @click="$emit('select', slot)">
        <span class="reel-rack">
          <span class="cell-pos">卷 {{ String(slot.slot_index).padStart(2, '0') }}</span>
          <span class="spool" aria-hidden="true"></span>
        </span>
        <span v-if="slot.item && !slot.dimmed" class="reel-info">
          <span>{{ slot.item.category || '已用' }} <b v-if="slot.item.low_stock" class="stock-alert">低库存</b></span>
          <strong class="cell-value">{{ slot.item.value || slot.item.mpn || slot.item.name || '—' }}</strong>
          <span>{{ slot.item.footprint || '—' }}</span>
          <span v-for="field in specs(slot)" :key="field.key">{{ field.label }} {{ field.value }}</span>
          <span v-if="marks(slot).length" class="mark">命中 · {{ marks(slot).join(' ') }}</span>
          <span class="mono">{{ slot.item.lcsc_code || '—' }}</span>
          <span class="stock">库存 {{ slot.quantity }}</span>
          <span v-if="slot.cell_value != null">{{ money(slot.cell_value) }}</span>
        </span>
        <span v-else-if="slot.item">其他类目</span>
        <span v-else class="vacancy"><el-icon><Plus /></el-icon>空槽位 · 点击放入物料</span>
      </button>
      <div v-if="slot.item" class="reel-actions">
        <el-image v-if="slot.item.image_url && !slot.dimmed" :src="slot.item.image_url" fit="contain" lazy
          :preview-src-list="[slot.item.image_url]" preview-teleported hide-on-click-modal>
          <template #error><span class="cell-photo-fallback"><el-icon><Picture /></el-icon></span></template>
        </el-image>
        <button type="button" @click="$emit('transfer', slot)">流转</button>
        <button type="button" @click="$emit('checkout', slot)">出库</button>
      </div>
    </article>
  </div>
</template>

<style scoped>
.reels {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 260px), 1fr));
  gap: 10px;
  margin-top: 12px;
}
.reel-face {
  flex: 1;
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  padding: 12px;
  color: var(--cms-text-2);
  text-align: left;
  font: 13px/1.5 var(--cms-font);
  cursor: pointer;
  background: transparent;
  border: none;
}
.reel-rack, .reel-info { display: grid; gap: 3px; overflow-wrap: anywhere; }
.reel-rack { justify-items: center; gap: 12px; color: var(--cms-faint); }
.occupied .reel-rack { color: var(--cms-primary); }
.spool {
  width: 64px;
  aspect-ratio: 1;
  border-radius: 50%;
  border: 1px dashed currentColor;
  background: radial-gradient(circle, transparent 12%, currentColor 13% 15%, transparent 16%);
}
.occupied .spool {
  border-style: solid;
  box-shadow: inset 0 0 0 3px var(--cms-bg), 3px 4px 0 var(--cms-bg);
  background:
    radial-gradient(circle, var(--cms-bg) 10%, currentColor 11% 15%, var(--cms-bg) 16% 23%, transparent 24% 56%, var(--cms-bg) 57% 61%, currentColor 62%),
    repeating-conic-gradient(from 12deg, var(--cms-bg) 0 10deg, transparent 11deg 60deg),
    repeating-radial-gradient(circle, var(--cms-primary-line) 0 2px, var(--cms-primary-soft) 2px 4px);
}
.reel-actions { display: flex; border-top: 1px solid var(--cms-border); }
.reel-actions .el-image { width: 44px; height: 44px; }
.reel-actions button {
  flex: 1;
  min-height: 40px;
  border: none;
  border-left: 1px solid var(--cms-border);
  background: var(--cms-bg);
  color: var(--cms-primary);
  cursor: pointer;
}
.reel-actions button:last-child { color: var(--cms-text); }
.reel-actions button:is(:hover, :focus-visible) { background: var(--cms-primary); color: var(--cms-bg); }
</style>
