<template>
  <div class="brand-mark">
    <span class="brand-logo"><el-icon><Cpu /></el-icon></span>
    <span class="brand-copy">
      <strong>电子元件库</strong>
      <small>物料 · 物料盒 · BOM</small>
    </span>
  </div>
</template>

<style scoped>
.brand-mark {
  display: flex;
  align-items: center;
  gap: 12px;
}

.brand-logo {
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  width: 38px;
  height: 38px;
  border-radius: 1px;
  background: var(--cms-primary);
  box-shadow: 4px 4px 0 var(--cms-bg);
  color: var(--cms-bg);
  font-size: 20px;
}

.brand-copy {
  display: flex;
  flex-direction: column;
  line-height: 1.3;
}

.brand-copy strong {
  font-size: 16px;
  font-weight: 800;
  color: #f1f5f3;
  letter-spacing: 0.08em;
}

.brand-copy small {
  font-size: 11px;
  color: #aab8b4;
  letter-spacing: 0.04em;
}
</style>
