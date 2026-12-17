<template>
  <section>
    <strong>本条款材料核验</strong>
    <p v-if="materials.length">请对照原件核验。审核提交后保存，未提交的勾选会在关闭详情或重新匹配时清空。</p>
    <p v-else>未识别出明确的必需材料清单，请人工核对原文与附件。</p>
    <el-checkbox :model-value="confirmed" @change="toggle">已核对原文，确认本条款适用于本案</el-checkbox>
    <div v-for="(name, index) in materials" :key="name" class="material">
      <span>{{ name }}</span>
      <el-radio-group v-model="states[index]" size="small" :aria-label="name" :disabled="!confirmed" @change="update">
        <el-radio-button value="pending">待核验</el-radio-button>
        <el-radio-button value="verified">已核验</el-radio-button>
        <el-radio-button value="missing">确认缺件</el-radio-button>
      </el-radio-group>
    </div>
    <p v-if="missing.length" class="missing">需补充 {{ missing.join("、") }}</p>
    <p v-if="pending.length">待核验 {{ pending.join("、") }}</p>
    <p v-if="materials.length && !pending.length && !missing.length">本条所列材料均已人工核验，请继续核对其余适用条款。</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { Citation } from "@/api/afterSales";

const props = defineProps<{ materials: string[]; confirmed: boolean }>();
const emit = defineEmits<{ change: [Citation["materials"] | null] }>();
const states = ref<Citation["materials"][string][]>([]);
const missing = computed(() => props.materials.filter((_, i) => states.value[i] === "missing"));
const pending = computed(() => props.materials.filter((_, i) => states.value[i] === "pending"));

function update() {
  emit("change", Object.fromEntries(props.materials.map((name, i) => [name, states.value[i]])));
}

function toggle() {
  if (props.confirmed) emit("change", null);
  else update();
}

watch(() => props.confirmed, () => {
  states.value = props.materials.map(() => "pending");
}, { immediate: true });
</script>

<style scoped>
section { margin-top: 12px; padding: 14px; border: 1px solid var(--el-border-color); border-radius: 8px; }
.material { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
p { color: var(--el-text-color-regular); margin: 8px 0; }
.missing { color: var(--el-color-danger); font-weight: 600; }
</style>
