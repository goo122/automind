<template>
  <div class="system-status-page">
    <ModuleHubBar hub="governance" />
    <PageHeader
      title="系统状态"
      description="查看系统核心服务的运行健康状况（仅管理员可见）。"
    >
      <template #actions>
        <el-button type="primary" :loading="loading" @click="loadAll">
          重新检测
        </el-button>
      </template>
    </PageHeader>

    <el-alert
      v-if="ready"
      :type="ready.status === 'ready' ? 'success' : 'error'"
      show-icon
      :closable="false"
      :title="ready.status === 'ready' ? '数据与文件存储服务正常' : '部分基础服务异常，请联系运维处理'"
    />

    <el-alert
      v-if="errorMessage"
      :title="errorMessage"
      type="warning"
      show-icon
      :closable="false"
    />

    <el-alert
      v-if="readyErrorMessage"
      :title="readyErrorMessage"
      type="error"
      show-icon
      :closable="false"
    />

    <SectionCard title="核心服务检查" data-testid="infra-ready-card" :loading="loading">
      <template #extra>
        <el-tag
          v-if="ready"
          size="small"
          :type="ready.status === 'ready' ? 'success' : 'danger'"
          data-testid="infra-overall-tag"
        >
          {{ ready.status === "ready" ? "服务正常" : "服务异常" }}
        </el-tag>
      </template>

      <el-descriptions v-if="ready" :column="1" border>
        <el-descriptions-item label="数据服务">
          <el-tag
            size="small"
            :type="ready.database.ok ? 'success' : 'danger'"
            data-testid="db-health-tag"
          >
            {{ ready.database.ok ? "正常" : "异常" }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="文件存储服务">
          <el-tag
            size="small"
            :type="ready.storage.ok ? 'success' : 'danger'"
            data-testid="s3-health-tag"
          >
            {{ ready.storage.ok ? "正常" : "异常" }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item v-if="probe" label="文档安全扫描">
          <el-tag size="small" :type="scannerStatus.type" data-testid="scanner-status-tag">
            {{ scannerStatus.label }}
          </el-tag>
        </el-descriptions-item>
      </el-descriptions>

      <TechDetails v-if="probe || ready" title="查看技术详情（仅管理员可见）">
        <el-descriptions v-if="probe" :column="2" border size="small" class="mb-3">
          <el-descriptions-item label="服务标识">{{ probe.data.service }}</el-descriptions-item>
          <el-descriptions-item label="版本号">{{ probe.data.version }}</el-descriptions-item>
          <el-descriptions-item label="运行环境">{{ probe.data.app_env }}</el-descriptions-item>
          <el-descriptions-item label="默认模型提供方">
            {{ probe.data.model_provider }}
          </el-descriptions-item>
          <el-descriptions-item label="文件扫描器">
            {{ probe.data.malware_scanner }}
          </el-descriptions-item>
          <el-descriptions-item label="请求追踪号">
            <code>{{ probe.request_id }}</code>
          </el-descriptions-item>
        </el-descriptions>
        <div v-if="ready" class="tech-deps">
          <div>数据服务详情：<code>{{ ready.database.detail }}</code></div>
          <div>存储服务详情：<code>{{ ready.storage.detail }}</code></div>
        </div>
      </TechDetails>
    </SectionCard>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { fetchHealthReady, fetchMetaProbe } from "@/api/auth";
import type { MetaProbeResponse, ReadyStatus } from "@/api/types";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import TechDetails from "@/components/TechDetails.vue";

const loading = ref(false);
const errorMessage = ref<string | null>(null);
const readyErrorMessage = ref<string | null>(null);
const probe = ref<MetaProbeResponse | null>(null);
const ready = ref<ReadyStatus | null>(null);
const scannerStatus = computed(() => {
  if (probe.value?.data.malware_scanner === "noop") {
    return { type: "warning" as const, label: "未启用" };
  }
  if (probe.value?.data.malware_scanner === "clamav") {
    return { type: "info" as const, label: "已配置，尚未检测连通性" };
  }
  return { type: "info" as const, label: "未知配置" };
});

async function loadAll(): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  readyErrorMessage.value = null;
  probe.value = null;
  ready.value = null;

  const [probeRes, readyRes] = await Promise.allSettled([fetchMetaProbe(), fetchHealthReady()]);

  if (probeRes.status === "fulfilled") {
    probe.value = probeRes.value;
  } else {
    errorMessage.value = "未能获取系统基础信息，请稍后重试";
  }

  if (readyRes.status === "fulfilled") {
    ready.value = readyRes.value;
  } else {
    readyErrorMessage.value = "核心服务健康检测未通过，请联系系统运维";
  }

  loading.value = false;
}

onMounted(() => {
  void loadAll();
});
</script>

<style scoped>
.system-status-page {
  max-width: 860px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.tech-deps {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--am-text-muted);
}
</style>
