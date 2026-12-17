<template>
  <section class="charts" aria-label="经营图表">
    <article class="panel" data-testid="auction-chart">
      <header>
        <h3>每周拍卖量</h3>
        <div class="legend">
          <span v-for="item in outcomes" :key="item.key">
            <i :style="{ background: item.color }" />{{ item.label }}
          </span>
        </div>
      </header>
      <div class="plot">
        <div
          v-for="tick in ticks"
          :key="tick"
          class="gridline"
          :style="{ bottom: percent(tick, ceiling) }"
        >
          <span>{{ tick }}</span>
        </div>
        <button
          v-for="week in weeks"
          :key="week.week_end"
          type="button"
          class="column"
          :aria-label="describe(week) + '，查看周报'"
          @click="router.push({ path: '/auction-weekly', query: { week_end: week.week_end } })"
        >
          <span v-if="week.total" class="count">{{ week.total }}</span>
          <span class="stack" :style="{ height: percent(week.total, ceiling) }">
            <span
              v-for="item in outcomes"
              :key="item.key"
              :style="{ background: item.color, height: percent(week[item.key], week.total) }"
            />
          </span>
          <span class="date">{{ week.week_end.slice(5).replace('-', '/') }}</span>
          <span class="tip">{{ describe(week) }}</span>
        </button>
      </div>
      <footer>近 8 个完整周 · 按周日标记，点击查看周报。仅统计已录入单据。</footer>
    </article>

    <article class="panel" data-testid="mix-chart">
      <header>
        <h3>{{ inventory ? '在库及在拍车辆' : '累计拍卖结果' }}</h3>
        <div class="switch">
          <button :aria-pressed="!inventory" @click="inventory = false">拍卖</button>
          <button :aria-pressed="inventory" @click="inventory = true">库龄</button>
        </div>
      </header>
      <div class="breakdown">
        <div class="ring" :style="{ background: ring }">
          <div>
            <strong>{{ total.toLocaleString() }}</strong>
            <span>{{ inventory ? '车辆（台）' : '拍卖（单）' }}</span>
          </div>
        </div>
        <div class="parts">
          <div v-for="part in parts" :key="part.label" class="part">
            <span><i :style="{ background: part.color }" />{{ part.label }}</span>
            <b>{{ part.value }}</b>
            <span>{{ total ? (100 * part.value / total).toFixed(1) + '%' : '—' }}</span>
          </div>
        </div>
      </div>
      <footer>
        <span>{{ total ? (inventory ? '按当前库龄分组' : '按累计单数计算占比') : '当前暂无记录' }}</span>
        <router-link
          v-if="!inventory || canDisposition"
          :to="inventory ? '/vehicle-disposition' : '/auction-weekly'"
        >
          {{ inventory ? '查看库存处置' : '查看成交周报' }} →
        </router-link>
      </footer>
    </article>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import type { AnalyticsOverviewData } from "@/api/analytics";
import { useScopeStore } from "@/stores/scope";
import { PERM_PROJECT_DISPOSITION_READ } from "@/utils/permissions";

const props = defineProps<{ data: AnalyticsOverviewData }>();
const router = useRouter();
const scope = useScopeStore();
const canDisposition = computed(() => scope.can(PERM_PROJECT_DISPOSITION_READ));
const inventory = ref(false);
const outcomes = [
  { key: "completed", label: "已成交", color: "#2563eb" },
  { key: "unsold", label: "流拍", color: "#f59e0b" },
  { key: "cancelled", label: "已取消", color: "#94a3b8" },
] as const;
const weeks = computed(() =>
  (props.data.weekly_deals ?? []).map((week) => ({
    ...week,
    total: week.completed + week.unsold + week.cancelled,
  })),
);
const step = computed(() =>
  Math.max(1, Math.ceil(Math.max(0, ...weeks.value.map((w) => w.total)) / 4)),
);
const ceiling = computed(() => step.value * 4);
const ticks = computed(() => [0, 1, 2, 3, 4].map((i) => i * step.value));

function percent(value: number, base: number) {
  return base ? (100 * value) / base + "%" : "0%";
}

function describe(week: (typeof weeks.value)[number]) {
  return (
    week.week_end +
    " 截止周 · " +
    (week.total
      ? outcomes.map((item) => item.label + " " + week[item.key]).join(" / ")
      : "暂无记录")
  );
}

const parts = computed(() => {
  const data = props.data;
  const aging = data.aging_vehicles_30d ?? 0;
  if (inventory.value) {
    return [
      { label: "不足 30 天", value: (data.in_stock_vehicles ?? 0) - aging, color: "#10b981" },
      { label: "30 天及以上", value: aging, color: "#f59e0b" },
    ];
  }
  const counts = {
    completed: data.completed_deals,
    unsold: data.unsold_deals,
    cancelled: data.cancelled_deals,
  };
  return outcomes.map((item) => ({ ...item, value: counts[item.key] ?? 0 }));
});
const total = computed(() => parts.value.reduce((sum, item) => sum + item.value, 0));
const ring = computed(() => {
  if (!total.value) return "#e2e8f0";
  let end = 0;
  const stops = parts.value.map((part) => {
    const start = end;
    end += part.value;
    return [part.color, percent(start, total.value), percent(end, total.value)].join(" ");
  });
  return "conic-gradient(" + stops.join(",") + ")";
});
</script>

<style scoped>
.charts {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(355px, 1fr);
  gap: 16px;
}

.panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid var(--am-border);
  border-radius: var(--am-radius-card);
  background: var(--am-surface);
  box-shadow: var(--am-shadow-card);
  padding: 20px 22px;
  color: var(--am-text-strong);
}

header,
footer,
.legend,
.breakdown {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

header {
  min-height: 32px;
}

h3 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
}

.legend,
footer,
.date,
.gridline {
  font-size: 12px;
  color: var(--am-text-muted);
}

footer {
  margin-top: auto;
  padding-top: 12px;
  border-top: 1px solid var(--am-border);
}

a {
  color: var(--am-primary);
  font-weight: 500;
  text-decoration: none;
}

a:hover {
  text-decoration: underline;
}

i {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 3px;
  margin-right: 6px;
}

button {
  background: transparent;
  color: inherit;
  font: inherit;
  border: 0;
  cursor: pointer;
}

.plot {
  position: relative;
  display: flex;
  height: 156px;
  margin: 30px 0 42px 28px;
}

.gridline {
  position: absolute;
  width: 100%;
  border-top: 1px dashed #e2e8f0;
}

.gridline span {
  position: absolute;
  right: 102%;
  transform: translateY(-50%);
  font-variant-numeric: tabular-nums;
}

.column {
  display: flex;
  flex-direction: column;
  justify-content: end;
  align-items: center;
  position: relative;
  flex: 1;
  padding: 0;
  min-width: 0;
  border-radius: 8px 8px 0 0;
  transition: background-color 0.15s ease;
}

.column:hover,
.column:focus-visible {
  background: rgba(37, 99, 235, 0.06);
}

.stack {
  flex-shrink: 0;
  width: min(50%, 42px);
  display: flex;
  flex-direction: column-reverse;
  border-radius: 6px 6px 2px 2px;
  overflow: hidden;
  transition: transform 0.15s ease;
}

.column:hover .stack {
  transform: translateY(-2px);
}

.count {
  margin-bottom: 5px;
  font-size: 12.5px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: var(--am-text-strong);
}

.date {
  position: absolute;
  top: calc(100% + 9px);
  font-variant-numeric: tabular-nums;
}

.tip {
  display: none;
  position: absolute;
  top: -34px;
  padding: 7px 10px;
  border-radius: 8px;
  z-index: 3;
  background: #0f172a;
  color: #ffffff;
  font-size: 12px;
  width: max-content;
  max-width: 230px;
  box-shadow: var(--am-shadow-float);
}

.column:hover .tip,
.column:focus-visible .tip {
  display: block;
}

.column:nth-of-type(-n + 4) .tip {
  left: 0;
}

.column:nth-last-of-type(-n + 4) .tip {
  right: 0;
}

.switch {
  display: flex;
  background: var(--am-surface-soft);
  border: 1px solid var(--am-border);
  padding: 3px;
  border-radius: 9px;
  font-size: 12.5px;
}

.switch button {
  padding: 4px 12px;
  border-radius: 6px;
  color: var(--am-text-muted);
  font-weight: 500;
  transition: background-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
}

.switch [aria-pressed="true"] {
  color: var(--am-primary);
  background: var(--am-surface);
  font-weight: 600;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.08);
}

.breakdown {
  flex: 1;
  justify-content: space-evenly;
  padding: 18px 0;
  gap: 20px;
}

.ring {
  width: clamp(132px, 11vw, 168px);
  aspect-ratio: 1;
  border-radius: 50%;
  display: grid;
  place-items: center;
  box-shadow: inset 0 0 0 1px rgba(15, 23, 42, 0.04);
}

.ring div {
  width: 72%;
  aspect-ratio: 1;
  border-radius: 50%;
  background: var(--am-surface);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.06);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: var(--am-text-muted);
}

strong {
  font-size: 27px;
  font-weight: 800;
  line-height: 1.3;
  color: var(--am-text-strong);
  font-variant-numeric: tabular-nums;
}

.parts {
  flex: 1;
  max-width: 280px;
  font-size: 13px;
}

.part {
  display: grid;
  grid-template-columns: 1fr auto 52px;
  gap: 10px;
  align-items: center;
  padding: 8px 10px;
  border-radius: 8px;
  white-space: nowrap;
  transition: background-color 0.14s ease;
}

.part:hover {
  background: var(--am-surface-muted);
}

.part b {
  font-variant-numeric: tabular-nums;
}

.part span:last-child {
  text-align: right;
  color: var(--am-text-muted);
  font-variant-numeric: tabular-nums;
}

@media (max-width: 1120px) {
  .charts {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 580px) {
  .panel {
    padding: 14px;
  }
  .date {
    font-size: 10px;
  }
  .column:nth-of-type(even) .date {
    top: calc(100% + 23px);
  }
  .plot {
    margin: 30px 0 49px 18px;
  }
  .tip {
    max-width: 132px;
  }
  .breakdown {
    flex-direction: column;
  }
  .parts {
    width: 100%;
  }
}
</style>
