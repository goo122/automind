<template>
  <div class="inbox">
    <ModuleHubBar hub="ai" />
    <PageHeader title="待办中心" description="查看当前业务线的提醒与申请。原单处理后，下一次扫描会同步更新。">
      <template #actions>
        <el-button type="primary" :loading="inbox.loading" @click="inbox.refresh()">刷新待办</el-button>
      </template>
    </PageHeader>
    <el-alert v-if="inbox.error" :title="inbox.error" type="error" :closable="false" />
    <div class="metrics">
      <button v-for="card in cards" :key="card" :class="{ active: filter === card }" @click="filter = card">
        <span>{{ card }}</span>
        <strong>{{ count(card) }}</strong>
      </button>
    </div>
    <SectionCard title="业务提醒" :loading="inbox.loading && !inbox.data">
      <div class="toolbar">
        <div class="toolbar-left">
          <small v-if="inbox.data">数据同步于 {{ formatDateTime(inbox.data.scanned_at) }} · 未读 {{ inbox.data.unread }} 项</small>
          <el-button
            v-if="unreadVisible.length > 0"
            size="small"
            plain
            :disabled="inbox.loading"
            @click="batchAck"
          >
            本页全部已知悉 ({{ unreadVisible.length }})
          </el-button>
        </div>
        <el-input v-model="search" clearable placeholder="按单号、VIN、事项或责任人筛选" aria-label="筛选待办" />
      </div>
      <div class="tabs">
        <el-button v-for="name in tabs" :key="name" :type="filter === name ? 'primary' : 'default'"
          @click="filter = name">{{ name }} ({{ count(name) }})</el-button>
      </div>
      <el-table :data="visible" row-key="key" :row-class-name="rowClass" empty-text="当前范围暂无待办" data-testid="inbox-tasks">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="log">
              <strong>处理记录 · 最近 20 次</strong>
              <p v-for="(event,i) in row.events" :key="i">{{ formatDateTime(event.at) }} · {{ event.note }}</p>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="事项与来源" min-width="205">
          <template #default="{ row }">
            <strong><i v-if="!row.seen && row.actionable" title="未读"></i>{{ row.title }}</strong>
            <div class="reference">{{ row.reference }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="108">
          <template #default="{ row }">
            <el-tag :type="row.stage === 'done' ? 'success' : row.stage === 'overdue' ? 'danger' : row.stage === 'open' ? 'info' : 'warning'">
              {{ stageLabel(row) }}
            </el-tag>
            <div v-if="row.high && row.stage !== 'done'" class="risk">高风险</div>
          </template>
        </el-table-column>
        <el-table-column prop="reason" label="提醒说明" min-width="235" />
        <el-table-column label="岗位与负责人" min-width="186">
          <template #default="{ row }">
            {{ row.owner }}
            <div v-if="row.assignment">
              <el-tag size="small" :type="row.mine ? 'primary' : 'info'">
                {{ row.mine ? "我的 · " : "" }}{{ row.assignment === "accepted" ? "已接单" : row.assignment === "review" ? "待协助" : "待接单" }}
              </el-tag>
              <el-button v-if="row.mine && row.assignment !== 'accepted'" link type="primary"
                :disabled="inbox.loading" @click="inbox.refresh(row, 'accept')">接单</el-button>
              <el-button v-if="row.can_review" link type="primary" :disabled="inbox.loading"
                @click="inbox.refresh(row, 'review')">转交管理员</el-button>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="处理时限" min-width="186">
          <template #default="{ row }">
            <div v-if="row.deadline">
              <el-tag size="small" :type="row.level === 2 ? 'danger' : row.level ? 'warning' : 'info'">
                P{{ row.priority }} · {{ row.level === 2 ? '升级督办' : row.level ? '临期催办' : '计时中' }}
              </el-tag>
              <div>{{ formatDateTime(row.deadline) }}</div>
            </div>
            <small v-if="row.due">原单 {{ formatDateTime(row.due) }}</small>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="164" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.link && canOpen(row)" link type="primary" @click="open(row)">查看原单</el-button>
            <el-button v-if="row.actionable && !row.seen" link type="primary" :disabled="inbox.loading"
              @click="inbox.refresh(row)">已知悉</el-button>
            <small v-else-if="row.actionable && row.stage !== 'done'">已知悉</small>
          </template>
        </el-table-column>
      </el-table>
      <p class="note">按岗位与未完成任务数自动分派。接单后可在原单办理，复查通过后自动解除。已知悉仅消除本次提醒。</p>
    </SectionCard>
    <SectionCard v-if="scope.can(PERM_PROJECT_MEMBER_MANAGE_REGULAR)" title="岗位效率看板">
      <p class="note">当前未结按负责人岗位统计。近 30 天办结按最后处理岗位统计，用时从分派到巡检确认解除。</p>
      <el-table :data="inbox.data?.stats || []" data-testid="role-stats">
        <el-table-column label="岗位" min-width="120"><template #default="{ row }">{{ roles[row.role] || row.role }}</template></el-table-column>
        <el-table-column prop="pending" label="未结" />
        <el-table-column prop="overdue" label="已超时" />
        <el-table-column prop="completed" label="办结" />
        <el-table-column label="按时率"><template #default="{ row }">{{ row.completed ? Math.round(row.on_time * 100 / row.completed) + '%' : '—' }}</template></el-table-column>
        <el-table-column label="平均小时"><template #default="{ row }">{{ row.hours ?? '—' }}</template></el-table-column>
        <el-table-column label="质量评分" min-width="120"><template #default="{ row }">{{ row.ratings ? row.score + ' / 5（' + row.ratings + '次）' : '待评价' }}</template></el-table-column>
      </el-table>
      <h3>办结质量评价</h3>
      <p class="note">管理员可对他人办结的任务评分一次。1 分需改进，5 分优秀。先显示最早的 20 项。</p>
      <p class="note">仅在核实实际做法后选择处理方法。所选方法和评分将用于本业务线经验推荐，留空则只计评分。</p>
      <div v-for="record in inbox.data?.reviews" :key="record.key + ':' + record.version" class="toolbar">
        <span>{{ record.label }} · {{ record.name }} · {{ formatDateTime(record.finished) }}</span>
        <el-select v-model="methods[record.key + ':' + record.version]" clearable
          placeholder="实际处理方法（可选）" style="width: 320px; max-width: 100%">
          <el-option v-for="(label, code) in record.methods" :key="code" :label="label" :value="code" />
        </el-select>
        <el-rate v-model="scores[record.key + ':' + record.version]" />
        <el-button :disabled="inbox.loading || !scores[record.key + ':' + record.version]"
          @click="inbox.refresh(record, 'rate', scores[record.key + ':' + record.version], methods[record.key + ':' + record.version])">提交评价</el-button>
      </div>
      <small v-if="!inbox.data?.reviews?.length">暂无待评价任务</small>
    </SectionCard>
    <details>
      <summary>查看试点规则与解除条件</summary>
      <p>库存满 30 天、近 90 天最近两次均流拍或新能源车 SOH 低于 85% 时合并提醒。批次未经确认时列为待核实。</p>
      <p>交割以北京时间截止日次日零点为界，不足 1 天提醒，未登记日期的单列。工单超过 48 小时未关闭、理赔退回待补件时提醒。</p>
      <p>制度距失效不足 7 天、审批距截止不足 2 小时、租户每日算力或费用消耗达到额度的 80% 时提醒。当日未登记模型额度时提示核实。</p>
      <p>按当前权限和负责人分配。原单办结或触发条件消失后解除，来源缺失时需核实。页面可见时每分钟自动同步一次。</p>
    </details>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessageBox } from "element-plus";
import { useRouter } from "vue-router";
import ModuleHubBar from "@/components/ModuleHubBar.vue";
import PageHeader from "@/components/PageHeader.vue";
import SectionCard from "@/components/SectionCard.vue";
import { useInboxStore, type Task } from "@/stores/inbox";
import { useScopeStore } from "@/stores/scope";
import { formatDateTime } from "@/utils/format";
import {
  PERM_PROJECT_MEMBER_MANAGE_REGULAR,
  PERM_PROJECT_AGENT_WORK_ORDER_CREATE,
  PERM_PROJECT_CLAIM_REVIEW,
  PERM_PROJECT_DELIVERY,
  PERM_PROJECT_DISPOSITION_READ,
  PERM_PROJECT_DOC_UPLOAD,
  PERM_PROJECT_KB_MANAGE,
  PERM_PROJECT_QA_QUERY,
  PERM_TENANT_AUDIT_READ,
} from "@/utils/permissions";

const inbox = useInboxStore();
const scope = useScopeStore();
const roles: Record<string, string> = { analyst: "分析员", operator: "运营人员", project_admin: "业务线管理员" };
const scores = ref<Record<string, number>>({});
const methods = ref<Record<string, string>>({});
const router = useRouter();
const search = ref("");
const cards = ["我的待办", "即将到期", "已逾期", "高风险"] as const;
const tabs = ["全部", "分派给我", "临期催办", "升级督办", "我发起的申请", "待我审批", "待核实", "已完成"] as const;
type Filter = typeof cards[number] | typeof tabs[number];
const filter = ref<Filter>("我的待办");
const labels = { open: "处理中", due: "即将到期", overdue: "已逾期", verify: "待核实", done: "已完成" };
function stageLabel(item: Task) { return labels[item.stage]; }
function rowClass({ row }: { row: Task }) {
  return row.actionable && !row.seen && row.stage !== "done" ? "unread-row" : "";
}
function matches(t: Task, name: Filter) {
  if (name === "全部") return true;
  if (name === "临期催办") return t.level === 1;
  if (name === "升级督办") return t.level === 2;
  if (name === "分派给我") return t.mine && t.stage !== "done";
  if (name === "我的待办") return t.actionable && t.stage !== "done";
  if (name === "我发起的申请") return t.submitted;
  if (name === "待我审批") return t.approve;
  if (name === "高风险") return t.high && t.stage !== "done";
  return stageLabel(t) === name;
}
const tasks = computed(() => inbox.data?.items || []);
function count(name: Filter) { return tasks.value.filter(t => matches(t, name)).length; }
const visible = computed(() => tasks.value.filter(t => matches(t, filter.value)
  && [t.title,t.reference,t.owner,t.reason].join(" ").toLowerCase().includes(search.value.trim().toLowerCase())));
const unreadVisible = computed(() =>
  visible.value.filter((t) => t.actionable && !t.seen && t.stage !== "done"),
);
async function batchAck() {
  if (unreadVisible.value.length === 0) return;
  try {
    await ElMessageBox.confirm(
      `确认将当前列表中的 ${unreadVisible.value.length} 条未读提醒全部标为已知悉吗？（原单仍需前往办理）`,
      "批量已知悉",
      { type: "info" },
    );
  } catch {
    return;
  }
  await inbox.acknowledgeBatch(unreadVisible.value);
}
watch(() => scope.scopeEpoch, () => { search.value = ""; scores.value = {}; methods.value = {}; filter.value = "我的待办"; });

function canOpen(t: Task): boolean {
  switch (t.key.split(":")[0]) {
    case "vehicle": return scope.can(PERM_PROJECT_DISPOSITION_READ);
    case "rate_goal": return scope.can(PERM_PROJECT_QA_QUERY);
    case "delivery_goal": return scope.can(PERM_PROJECT_DELIVERY);
    case "claim_goal": return scope.can(PERM_PROJECT_CLAIM_REVIEW);
    case "goal": return scope.can(PERM_PROJECT_DISPOSITION_READ);
    case "patrol": return scope.can(PERM_PROJECT_QA_QUERY);
    case "delivery": return scope.can(PERM_PROJECT_DELIVERY);
    case "order": return scope.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE);
    case "claim": return scope.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE);
    case "policy": return scope.can(PERM_PROJECT_DOC_UPLOAD);
    case "budget": return scope.can(PERM_PROJECT_KB_MANAGE) || scope.can(PERM_TENANT_AUDIT_READ);
    case "approval": return scope.can(PERM_PROJECT_QA_QUERY) || scope.can(PERM_PROJECT_AGENT_WORK_ORDER_CREATE);
    default: return false;
  }
}

function open(t: Task) {
  const value = t.link;
  switch (t.key.split(":")[0]) {
    case "vehicle": return router.push({ path: "/vehicle-disposition", query: { vin: value } });
    case "rate_goal": return router.push("/insights");
    case "delivery_goal": return router.push("/delivery");
    case "claim_goal": return router.push("/claims");
    case "goal": return router.push(scope.can(PERM_PROJECT_QA_QUERY) ? "/assistant" : "/vehicle-disposition");
    case "patrol": return router.push("/insights");
    case "delivery": return router.push({ path: "/delivery", query: { deal: value } });
    case "order": return router.push({ path: "/after-sales", query: { order: value } });
    case "claim": return router.push({ path: "/claims", query: { claim: value } });
    case "policy": return router.push({ path: "/policies", query: { doc: value } });
    case "budget": return router.push("/ai-settings");
    case "approval": return scope.can(PERM_PROJECT_QA_QUERY)
      ? router.push({ path: "/agent", query: { approval: value } })
      : router.push({ path: "/after-sales", query: { requestVin: value } });
  }
}
</script>

<style scoped>
.inbox { max-width: 1440px; width: 100%; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
.metrics button { cursor: pointer; padding: 16px 20px; text-align: left; border-radius: var(--am-radius-card); background: var(--am-surface); color: var(--am-text-muted); border: 1px solid var(--am-border); border-left: 3px solid var(--am-primary); box-shadow: var(--am-shadow-card); transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease, background-color 0.16s ease; }
.metrics button:nth-child(2) { border-left-color: var(--am-warning); }
.metrics button:nth-child(3) { border-left-color: var(--am-danger); }
.metrics button:nth-child(4) { border-left-color: #7c3aed; }
.metrics button:hover { border-color: #93c5fd; box-shadow: var(--am-shadow-hover); transform: translateY(-2px); }
.metrics button.active { background: var(--am-primary-soft); border-color: var(--am-primary); color: var(--am-primary); }
.metrics span { font-size: 13px; font-weight: 600; }
.metrics strong { display: block; font-size: 29px; font-weight: 800; letter-spacing: -0.02em; margin-top: 8px; color: var(--am-text-strong); font-variant-numeric: tabular-nums; }
.metrics button:nth-child(3) strong, .risk { color: #dc2626; font-weight: 600; }
.metrics button:nth-child(2) strong { color: #d97706; }
.toolbar, .tabs { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; margin-bottom: 14px; }
.toolbar-left { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.tabs { justify-content: flex-start; gap: 6px; }
.tabs .el-button { margin: 0; border-radius: 999px; }
.toolbar .el-input { width: min(320px, 100%); }
small, .note, .reference, details { color: var(--am-text-muted); font-size: 13px; }
.reference { word-break: break-word; }
.log { padding: 10px 48px; background: var(--am-surface-muted); border-radius: 8px; }
i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 7px; background: #ef4444; box-shadow: 0 0 0 3px #fee2e2; }
:deep(.unread-row) { background-color: #f4f8ff; }
details { margin-top: 4px; padding: 14px 18px; background: var(--am-surface); border: 1px solid var(--am-border); border-radius: var(--am-radius-card); line-height: 1.65; }
summary { cursor: pointer; font-weight: 600; color: var(--am-text-strong); }
@media (max-width: 800px) { .metrics { grid-template-columns: repeat(2, 1fr); } }
</style>
