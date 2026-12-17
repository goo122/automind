<template>
  <el-drawer
    :model-value="modelValue"
    title="AI 业务副驾驶"
    size="min(600px, 96vw)"
    append-to-body
    @update:model-value="emit('update:modelValue', Boolean($event))"
  >
    <div class="copilot-body">
      <div class="copilot-launch">
        <div class="copilot-launch-head">
          <div class="copilot-brand-title">
            <span class="copilot-sparkle-box">
              <AmIcon name="sparkles" :size="15" />
            </span>
            <strong>快速发起跨模块任务或制度问答</strong>
          </div>
          <div class="copilot-pills">
            <button type="button" class="copilot-pill" @click="goTo('/assistant')">
              跨模块助手
            </button>
            <button type="button" class="copilot-pill" @click="goTo('/qa')">
              制度问答
            </button>
            <button
              v-if="scope.can(PERM_PROJECT_META_READ)"
              type="button"
              class="copilot-pill"
              @click="goTo('/inbox')"
            >
              待办中心
            </button>
          </div>
        </div>

        <el-input
          v-model="goalInput"
          placeholder="输入多模块业务目标或制度问题（如：排查库龄超30天车况、核对过户时限）..."
          clearable
          @keydown.enter.prevent="launchAssistant"
        />

        <div class="copilot-presets">
          <span class="copilot-preset-label">快捷场景：</span>
          <button
            v-for="preset in QUICK_PRESETS"
            :key="preset.label"
            type="button"
            class="copilot-preset-chip"
            @click="goalInput = preset.text"
          >
            {{ preset.label }}
          </button>
        </div>

        <div class="copilot-launch-actions">
          <el-button
            type="primary"
            size="small"
            :disabled="!goalInput.trim() || !canQuery"
            @click="launchAssistant"
          >
            <AmIcon name="zap" :size="13" class="mr-1" />
            交由跨模块助手规划
          </el-button>
          <el-button
            size="small"
            :disabled="!goalInput.trim() || !canQuery"
            @click="launchQa"
          >
            <AmIcon name="message" :size="13" class="mr-1" />
            去制度问答
          </el-button>
        </div>
      </div>

      <VehiclePlanner
        v-if="scope.tenantId && scope.projectId && canQuery"
        ref="plannerRef"
        :tenant="scope.tenantId"
        :project="scope.projectId"
      />
      <el-empty
        v-else
        description="请先选择业务线，或确认账号已开通智能业务查询权限"
        :image-size="64"
      />
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useRouter } from "vue-router";
import AmIcon from "@/components/AmIcon.vue";
import VehiclePlanner from "@/features/agent/VehiclePlanner.vue";
import { useScopeStore } from "@/stores/scope";
import { PERM_PROJECT_META_READ, PERM_PROJECT_QA_QUERY } from "@/utils/permissions";

const QUICK_PRESETS = [
  { label: "压库车处置分析", text: "分析库存满30天的车辆，核对成交和定价制度" },
  { label: "过户时限规则", text: "拍卖交割保证金和过户时限有什么要求？" },
  { label: "电池 SOH 复检标准", text: "电池健康度低于多少需要安排复检？" },
] as const;

const props = defineProps<{
  modelValue: boolean;
  initialVin?: string;
}>();

const emit = defineEmits<{
  "update:modelValue": [boolean];
  consumedVin: [];
}>();

const router = useRouter();
const scope = useScopeStore();
const goalInput = ref("");
const plannerRef = ref<{ runWithText?: (text: string) => void } | null>(null);

const canQuery = computed(() => scope.can(PERM_PROJECT_QA_QUERY));

function close(): void {
  emit("update:modelValue", false);
}

function goTo(path: string): void {
  close();
  void router.push(path);
}

function launchAssistant(): void {
  const goal = goalInput.value.trim();
  if (!goal) return;
  goalInput.value = "";
  close();
  void router.push({ path: "/assistant", query: { goal } });
}

function launchQa(): void {
  const q = goalInput.value.trim();
  if (!q) return;
  goalInput.value = "";
  close();
  void router.push({ path: "/qa", query: { q } });
}

watch(
  [() => props.modelValue, () => props.initialVin],
  async ([open, vin]) => {
    if (open && vin && vin.trim()) {
      const targetVin = vin.trim().toUpperCase();
      await nextTick();
      plannerRef.value?.runWithText?.(`综合评估 ${targetVin} 的车况、同城成交和历史理赔`);
      emit("consumedVin");
    }
  },
  { immediate: true },
);
</script>

<style scoped>
.copilot-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.copilot-launch {
  padding: 16px;
  border: 1px solid #dbeafe;
  border-radius: 14px;
  background: var(--am-gradient-hero);
  display: flex;
  flex-direction: column;
  gap: 12px;
  box-shadow: var(--am-shadow-xs);
}

.copilot-launch-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--am-text-strong);
}

.copilot-brand-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.copilot-sparkle-box {
  width: 26px;
  height: 26px;
  border-radius: 8px;
  background: var(--am-gradient-brand);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.copilot-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.copilot-pill {
  appearance: none;
  border: 1px solid var(--am-border);
  background: var(--am-surface);
  color: var(--am-text);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease;
}

.copilot-pill:hover {
  border-color: var(--am-primary);
  color: var(--am-primary);
}

.copilot-presets {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.copilot-preset-label {
  font-size: 12px;
  color: var(--am-text-muted);
}

.copilot-preset-chip {
  appearance: none;
  border: 1px solid #dbeafe;
  background: rgba(255, 255, 255, 0.85);
  color: #1e40af;
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 11.5px;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.copilot-preset-chip:hover {
  background: var(--am-primary-soft);
  border-color: var(--am-primary);
}

.copilot-launch-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mr-1 {
  margin-right: 4px;
}
</style>
