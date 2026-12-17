import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { change, timeline, type Row } from "../src/features/analytics/dashboard";

const PASSWORD = process.env.E2E_DEMO_PASSWORD ?? "DemoPass!2026";
const RUN_ID = Date.now().toString(36);
const DOC_TITLE = `E2E_拍卖交割规范_${RUN_ID}`;
const MODEL_CODE = `AM-E2E-${RUN_ID.toUpperCase()}`;

function buildScannedImagePdfBuffer(): Buffer {
  // Valid 1-page PDF with zero text and a full-bleed 2x2 RGB Image XObject covering [0 0 600 800].
  // Satisfies PyMuPDFParser scanned-page thresholds: visible_chars < 20 AND raster_ratio >= 0.65.
  const imgPixels = Buffer.from([
    240, 240, 240, 220, 220, 220,
    200, 200, 200, 180, 180, 180,
  ]);
  const streamCmd = "q\n600 0 0 800 0 0 cm\n/Im0 Do\nQ\n";

  const objects: Array<string | Buffer> = [
    "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
    "2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
    "3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
    Buffer.concat([
      Buffer.from(
        `4 0 obj\n<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Length ${imgPixels.length} >>\nstream\n`,
        "ascii",
      ),
      imgPixels,
      Buffer.from("\nendstream\nendobj\n", "ascii"),
    ]),
    `5 0 obj\n<< /Length ${Buffer.byteLength(streamCmd, "ascii")} >>\nstream\n${streamCmd}endstream\nendobj\n`,
  ];

  const chunks: Buffer[] = [Buffer.from("%PDF-1.4\n", "ascii")];
  const offsets: number[] = [0];
  let cursor = chunks[0].length;

  for (const obj of objects) {
    offsets.push(cursor);
    const buf = typeof obj === "string" ? Buffer.from(obj, "ascii") : obj;
    chunks.push(buf);
    cursor += buf.length;
  }

  const xrefStart = cursor;
  const xrefLines = [`xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`];
  for (let i = 1; i <= objects.length; i += 1) {
    xrefLines.push(`${String(offsets[i]).padStart(10, "0")} 00000 n \n`);
  }
  xrefLines.push(
    `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefStart}\n%%EOF\n`,
  );
  chunks.push(Buffer.from(xrefLines.join(""), "ascii"));
  return Buffer.concat(chunks);
}

async function resolveFieldLocator(page: Page, testId: string) {
  const wrapper = page.getByTestId(testId);
  const tag = await wrapper.evaluate((el) => el.tagName.toLowerCase());
  return tag === "input" || tag === "textarea" ? wrapper : wrapper.locator("input, textarea").first();
}

async function fillField(page: Page, testId: string, value: string): Promise<void> {
  const target = await resolveFieldLocator(page, testId);
  await target.fill(value);
}

async function loginViaUi(page: Page, email: string, useKeyboard = false): Promise<void> {
  await page.goto("/login");
  await expect(page.getByTestId("login-email")).toBeVisible();
  await fillField(page, "login-email", email);
  await fillField(page, "login-password", PASSWORD);

  if (useKeyboard) {
    const passInput = await resolveFieldLocator(page, "login-password");
    await passInput.press("Enter");
  } else {
    await page.getByTestId("login-submit").click();
  }
  await page.waitForURL("**/workspace");
  await expect(page.getByTestId("user-menu-btn")).toBeVisible();
}

test("质保理赔筛选、单案详情与车辆档案", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.getByText("质保理赔", { exact: true }).first().click();
  const search = page.getByPlaceholder("单号、VIN 或车型");
  await search.fill("clm-2026-a001");
  await search.press("Enter");
  await expect(page.getByRole("button", { name: "看详情" })).toHaveCount(1);
  await page.getByRole("button", { name: "看详情" }).click();
  const detail = page.getByRole("dialog");
  await expect(detail).toContainText("LSVAM2026E9000102");
  await expect(detail).toContainText("里程");
  await expect(detail).toContainText("售后工单");
  const match = detail.getByRole("button", { name: "匹配政策" });
  await expect(match).toBeDisabled();
  const region = detail.getByPlaceholder("适用地区，如上海");
  await region.fill("上海");
  await match.click();
  const evidence = detail.locator("details").filter({ hasText: "二手车售后质保、整备翻新与延保服务规范" })
    .filter({ hasText: "2 项材料" }).first();
  await evidence.locator("summary").click();
  await expect(evidence).toContainText("政策未标注地区");
  await expect(evidence.locator(".excerpt")).toBeVisible();
  const confirm = evidence.getByText("已核对原文，确认本条款适用于本案");
  const missing = evidence.getByText("确认缺件").first();
  await expect(evidence).toContainText("待核验 电子保单、保养记录");
  await expect(evidence.getByRole("radio", { name: "确认缺件" }).first()).toBeDisabled();
  await confirm.click();
  await missing.click();
  await expect(evidence).toContainText("需补充 电子保单");
  await expect(evidence).toContainText("待核验 保养记录");
  await evidence.getByText("已核验", { exact: true }).first().click();
  await evidence.getByText("已核验", { exact: true }).last().click();
  await expect(evidence).toContainText("本条所列材料均已人工核验");
  await confirm.click();
  await expect(evidence).toContainText("待核验 电子保单、保养记录");
  await region.fill("杭州");
  await expect(evidence).toHaveCount(0);
  await expect(detail.getByText("CLM-2026-A001", { exact: true })).toHaveCount(1);
  await page.keyboard.press("Escape");
  await search.fill("no-such-claim");
  await search.press("Enter");
  await expect(page.getByText("未找到匹配的理赔案件")).toBeVisible();
  await page.getByRole("button", { name: "重置" }).click();
  await expect(page.getByText("CLM-2026-A002")).toBeVisible();
});

test("质保理赔退回补件、复核通过与统计下钻", async ({ page, browser, baseURL }) => {
  const number = process.env.E2E_CLAIM_NUMBER ?? "";
  test.skip(!/^F6-E2E-[0-9a-f]{16}$/.test(number), "仅对临时验收案件执行写入");
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.getByText("质保理赔", { exact: true }).first().click();
  const search = page.getByPlaceholder("单号、VIN 或车型");
  await search.fill(number);
  await search.press("Enter");
  const row = page.locator("tr").filter({ hasText: number });
  const detail = page.locator(".el-drawer");
  async function open() {
    await row.getByText("看详情").click();
    await expect(detail.getByText(/案件核对/)).toBeVisible();
  }
  async function act(label: string, note: string) {
    await detail.getByPlaceholder("填写审核依据、缺件要求或补交说明").fill(note);
    await detail.getByRole("button", { name: label, exact: true }).click();
    await page.locator(".el-message-box__btns .el-button--primary").click();
    await expect(detail).toBeHidden();
  }
  await open();
  await expect(detail).toContainText("疑似重复");
  await detail.getByRole("button", { name: "CLM-2026-A001" }).click();
  await expect(detail.getByText("CLM-2026-A001", { exact: true })).toBeVisible();
  await detail.getByRole("button", { name: number }).click();
  await expect(detail).toContainText("样本少于 5 件");
  await act("退回补件", "演示补交保养记录");
  await expect(row).toContainText("待补件");
  const operator = await browser.newContext({ baseURL });
  try {
    const submission = await operator.newPage();
    await loginViaUi(submission, "operator_a1@automind.demo");
    await submission.goto("/claims");
    const query = submission.getByPlaceholder("单号、VIN 或车型");
    await query.fill(number);
    await query.press("Enter");
    await submission.locator("tr").filter({ hasText: number }).getByText("看详情").click();
    const drawer = submission.locator(".el-drawer");
    await drawer.getByPlaceholder("填写审核依据、缺件要求或补交说明").fill("已核对演示附件");
    await drawer.getByRole("button", { name: "提交复核", exact: true }).click();
    await submission.locator(".el-message-box__btns .el-button--primary").click();
    await expect(drawer).toBeHidden();
  } finally {
    await operator.close();
  }
  await search.press("Enter");
  await expect(row).toContainText("待复核");
  await open();
  await detail.getByPlaceholder("适用地区，如上海").fill("上海");
  await detail.getByRole("button", { name: "匹配政策" }).click();
  const clause = detail.locator("details").filter({ hasText: "2 项材料" }).first();
  await clause.locator("summary").click();
  await clause.getByText("已核对原文，确认本条款适用于本案").click();
  await clause.getByText("已核验", { exact: true }).first().click();
  await clause.getByText("已核验", { exact: true }).last().click();
  await act("通过", "演示条款与材料已人工核对");
  await expect(row).toContainText("已核准");
  await expect(page.locator(".overview")).toContainText("100.0%");
  await page.locator(".overview button").filter({ hasText: "已核准" }).click();
  await open();
  await expect(detail.locator("article")).toHaveCount(3);
  await expect(detail.locator("article").first()).toContainText("保养记录（已核验）");
  await detail.getByText("查看引用原文").click();
  await expect(detail.locator(".original")).toContainText("电子保单与保养记录");
});

test("汽车业务助手在库存计划展示同类经验，清除短期记忆保留办结记录", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.route("**/inbox/scan", async route => {
    const response = await route.fetch();
    const json = await response.json();
    const record = { key: "vehicle:demo", version: 3, finished: new Date().toISOString(),
      label: "库存复检样例", rating: 5, timely: true, method: "复检车况和电池健康度" };
    json.data.memory = { history: [record], recommendations: [
      { topic: "vehicle", score: 4.5, samples: 2, timely: 2, method: record.method, references: [record] },
    ] };
    await route.fulfill({ response, json });
  });
  await page.goto("/assistant");
  const history = page.getByTestId("personal-history");
  await history.locator("summary").click();
  await expect(history).toContainText("库存复检样例");
  await page.getByRole("button", { name: "从库存追查理赔" }).click();
  await expect(page.getByTestId("case-advice")).toContainText("复检车况和电池健康度");
  await page.getByTestId("task-memory").getByText("清除记忆").click();
  await expect(page.getByTestId("case-advice")).toHaveCount(0);
  await expect(history).toContainText("库存复检样例");
  await page.locator("summary").filter({ hasText: "复检车况和电池健康度" }).click();
  await expect(page.getByText(/库存复检样例 · 版本 3/)).toBeVisible();
});

test("经营目标展示排队原因并按当前分派版本接单（模拟待办）", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  const task = { key: "goal:stock", link: "stock", owner: "库存运营 · 排队中", stage: "verify",
    reason: "有权限的成员均在跟进其他目标", mine: false, assignment: "", assignment_version: 4 };
  const board = () => ({ data: {
    scanned_at: new Date().toISOString(), unread: 0, items: [task],
    goals: [{ id: "stock", metric: "inventory", days: 30, percent: 20, gap: "缺少快照", status: "waiting" }],
  } });
  await page.route("**/inbox/scan", route => route.fulfill({ json: board() }));
  await page.route("**/inbox/dispatch", route => {
    expect(route.request().postDataJSON()).toEqual({ key: task.key, version: 4, action: "accept" });
    task.assignment = "accepted";
    return route.fulfill({ json: board() });
  });
  await page.goto("/assistant");
  const panel = page.getByTestId("inventory-goal");
  await expect(panel).toContainText("待分派 1 项");
  await expect(panel).toContainText(task.reason);
  const accept = panel.getByRole("button", { name: "接单跟进" });
  await expect(accept).toHaveCount(0);
  Object.assign(task, { mine: true, owner: "库存运营 · padmin_a1", assignment: "assigned", reason: "缺少快照" });
  await panel.getByRole("button", { name: "刷新分派" }).click();
  await expect(panel).toContainText("已分派 1 项");
  await accept.click();
  await expect(panel).toContainText("已接单");
  await expect(accept).toHaveCount(0);
});

test("经营目标需确认启动，刷新后可继续跟踪并停止", async ({ page }) => {
  await loginViaUi(page, "padmin_b1@automind.demo");
  await page.goto("/assistant");
  const panel = page.getByTestId("inventory-goal");
  const start = panel.getByRole("button", { name: "确认启动目标" });
  await expect(start).toBeEnabled();
  let creates = 0;
  page.on("request", request => {
    if (request.method() === "POST" && request.url().endsWith("/agent/goals")) creates++;
  });
  await page.getByRole("textbox", { name: "业务目标" }).fill("在未来45天内，将积压车辆数量降低25%，每周分析执行效果");
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(panel.locator("input").first()).toHaveValue("45");
  await expect(panel.locator("input").last()).toHaveValue("25");
  expect(creates).toBe(0);
  await start.click();
  const stop = panel.getByRole("button", { name: "停止目标" });
  await expect(stop).toBeVisible();
  expect(creates).toBe(1);
  await page.getByRole("textbox", { name: "业务目标" }).fill("未来30天内将成交率提升至85%");
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(panel.locator("input").last()).toHaveValue("85");
  await start.click();
  await expect(panel.getByText(/执行中 2 项/)).toBeVisible();
  const allocation = panel.getByTestId("goal-allocation");
  await expect(allocation).toContainText("待分派 0 项");
  await allocation.getByRole("button", { name: "刷新分派" }).click();
  await expect(allocation.getByRole("button")).toBeEnabled();
  expect(creates).toBe(2);
  await page.reload();
  await expect(panel.getByText("45 天压降 25%", { exact: true })).toBeVisible();
  await panel.getByRole("button", { name: /拍卖成交率/ }).click();
  await expect(panel.getByText("30 天达到 85%", { exact: true })).toBeVisible();
  await stop.click();
  await page.locator(".el-popconfirm:visible button.el-button--primary").click();
  await expect(panel.getByText(/执行中 1 项/)).toBeVisible();
  await panel.getByRole("button", { name: /积压库存/ }).click();
  await stop.click();
  await page.locator(".el-popconfirm:visible button.el-button--primary").click();
  await expect(panel.getByText("已停止", { exact: true })).toBeVisible();
  await expect(start).toBeEnabled();
  await expect(allocation).toContainText("已分派 0 项");
  await expect(allocation).toContainText("待分派 0 项");
});

test("主动巡检自动刷新、手动复查且同一异常不重复建单", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.clock.install();
  const scan = () => page.waitForResponse(r => r.url().endsWith("/inbox/scan") && r.ok());
  const first = scan();
  await page.goto("/assistant");
  await first;
  await expect(page.getByTestId("patrol")).toContainText("每分钟巡检");
  await expect(page.getByText(/最近巡检/)).toBeVisible();
  const automatic = scan();
  await page.clock.fastForward(61000);
  const { data } = await (await automatic).json();
  const keys = data.items.map((t: { key: string }) => t.key);
  expect(keys).toContain("patrol:rate");
  expect(keys).toContain("patrol:claims");
  expect(new Set(keys).size).toBe(keys.length);
  const manual = scan();
  await page.getByRole("button", { name: "立即巡检" }).click();
  expect((await (await manual).json()).data.unread).toBe(data.unread);
});

test("重新规划在临时失败后恢复，报告生成失败时不自动重放", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  let plans = 0;
  let reports = 0;
  await page.route("**/agent/coordinate", route => {
    if (++plans === 1) return route.fulfill({ status: 503 });
    return route.continue();
  });
  await page.route("**/analytics/reports", route => {
    reports++;
    return route.fulfill({ status: 503 });
  });
  await page.getByRole("textbox", { name: "业务目标" }).fill("生成经营周报");
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(page.getByText("已通过一次重试恢复任务规划。")).toBeVisible();
  expect(plans).toBe(2);
  const generate = page.getByRole("button", { name: "确认生成报告草稿" });
  await generate.click();
  await expect(page.locator(".assistant .el-alert--warning")).toBeVisible();
  await expect(generate).toBeEnabled();
  expect(reports).toBe(1);
});

test("重新规划从已提交的库存进度恢复，选车步骤只请求一次", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  let selected = 0;
  await page.route("**/inventory-runs/*/advance", async route => {
    if (!route.request().postDataJSON().vin) return route.continue();
    selected++;
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    await route.abort("failed");
  });
  await page.getByRole("button", { name: "从库存追查理赔" }).click();
  const vin = "LSVAM2026EV000107";
  await page.getByTestId("workflow-vehicles").getByRole("row").filter({ hasText: vin })
    .getByText("选定并继续").click();
  await expect(page.getByText(/已从服务端恢复库存进度/)).toBeVisible();
  await expect(page.getByTestId("vehicle-plan")).toContainText(vin);
  expect(selected).toBe(1);
});

test("重新规划核对未推进的库存版本后仅补发中断步骤", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  const versions: number[] = [];
  let checks = 0;
  await page.route("**/inventory-runs/*", route => {
    if (route.request().method() === "GET") checks++;
    return route.continue();
  });
  await page.route("**/inventory-runs/*/advance", route => {
    versions.push(route.request().postDataJSON().revision);
    if (versions.length === 1) return route.fulfill({ status: 502 });
    return route.continue();
  });
  await page.getByRole("button", { name: "从库存追查理赔" }).click();
  await expect(page.getByText(/已核对任务进度并重试中断步骤/)).toBeVisible();
  await expect(page.getByTestId("workflow-vehicles")).toContainText("选定并继续");
  expect(versions).toEqual([0, 0]);
  expect(checks).toBe(1);
});

test("重新规划遇到持续故障只重试一次，参数错误直接停止", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  let calls = 0;
  await page.route("**/agent/coordinate", route => {
    calls++;
    return route.fulfill({ status: calls <= 2 ? 504 : 422 });
  });
  const button = page.getByRole("button", { name: "按成交率决定排查" });
  await button.click();
  await expect(page.locator(".assistant .el-alert--warning")).toBeVisible();
  await expect(button).toBeEnabled();
  expect(calls).toBe(2);
  await button.click();
  await expect(button).toBeEnabled();
  await expect(page.locator(".assistant .el-alert--warning")).toBeVisible();
  expect(calls).toBe(3);
  await expect(page.getByTestId("business-plan")).toHaveCount(0);
});

test("任务记忆补齐 VIN，刷新后继续查询，换车和清除均不复用旧车", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  const memory = page.getByTestId("task-memory");
  const vehicle = page.getByTestId("vehicle-plan");
  const ask = async (text: string) => {
    await page.getByRole("textbox", { name: "业务目标" }).fill(text);
    await page.getByRole("button", { name: "规划并执行查询" }).click();
  };
  await ask("查理赔记录");
  await expect(memory).toContainText("补充 VIN 后查询理赔");
  await ask("LSVAM2026E9000102");
  await expect(vehicle).toContainText("理赔");
  await page.reload();
  await expect(memory).toContainText("LSVAM2026E9000102");
  await expect(vehicle).toHaveCount(0);
  await memory.getByText("再查交割").click();
  await expect(vehicle).toContainText("LSVAM2026E9000102");
  await expect(vehicle).toContainText("交割");
  await ask("LSVAM2026E9000101 查车况");
  await expect(memory).toContainText("LSVAM2026E9000101");
  await ask("再查理赔");
  await expect(vehicle).toContainText("LSVAM2026E9000101");
  await memory.getByText("清除记忆").click();
  await page.reload();
  await expect(page.getByRole("textbox", { name: "业务目标" })).toBeVisible();
  await expect(memory).toHaveCount(0);
  await ask("查理赔");
  await expect(page.getByTestId("business-plan")).toContainText("请提供一辆车");
});

test("任务记忆继承库存库龄，再筛 SOH 后按选定 VIN 追问", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  const memory = page.getByTestId("task-memory");
  const results = page.getByTestId("workflow-vehicles");
  await page.getByRole("textbox", { name: "业务目标" }).fill("分析库存满32天的车辆");
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(results).toContainText("LSVAM2026EV000107");
  await page.reload();
  await memory.getByText("只看低 SOH").click();
  await expect(page.getByTestId("business-plan")).toContainText("满32天");
  await expect(results).toContainText("LSVAM2026EV000107");
  const choose = results.getByRole("row").filter({ hasText: "LSVAM2026EV000107" }).getByText("选定并继续");
  if (await choose.count()) await choose.click();
  await expect(memory).toContainText("LSVAM2026EV000107");
  await memory.getByText("再查理赔").click();
  await expect(page.getByTestId("vehicle-plan")).toContainText("LSVAM2026EV000107");
});

test("任务记忆不重放工单草稿，到期后追问需重新选车", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.clock.install();
  await page.goto("/assistant");
  const memory = page.getByTestId("task-memory");
  await page.getByRole("button", { name: "单车理赔与复检" }).click();
  await expect(page.getByTestId("vehicle-plan")).toContainText("1200 元");
  await page.reload();
  await expect(memory).toContainText("LSVAM2026E9000102");
  await expect(page.getByTestId("vehicle-plan")).toHaveCount(0);
  await memory.getByText("再查理赔").click();
  await expect(page.getByTestId("vehicle-plan")).toContainText("理赔");
  await expect(page.getByRole("button", { name: "确认并提交审批" })).toHaveCount(0);
  await page.clock.fastForward(15 * 60_000 + 1000);
  await expect(memory).toHaveCount(0);
  await page.getByRole("textbox", { name: "业务目标" }).fill("再查交割");
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(page.getByTestId("business-plan")).toContainText("请提供一辆车");
});

test("任务记忆切换经营周期，业务线切换清除上下文", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  const memory = page.getByTestId("task-memory");
  await page.getByRole("textbox", { name: "业务目标" }).fill("本月经营情况");
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(memory).toContainText("本月经营分析");
  await memory.getByText("切换分析周期").click();
  await expect(memory).toContainText("近30天经营分析");
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option", { name: "车辆保险理赔项目" }).click();
  await expect(memory).toHaveCount(0);
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option", { name: "汽车拍卖运营项目" }).click();
  await page.goto("/assistant");
  await expect(page.getByRole("textbox", { name: "业务目标" })).toBeVisible();
  await expect(memory).toHaveCount(0);
});

test("汽车业务助手联查成交和库存，确认后生成报告并带入处置任务", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  let reports = 0;
  page.on("request", request => {
    if (request.method() === "POST" && request.url().endsWith("/analytics/reports")) reports++;
  });
  await page.getByRole("button", { name: "经营复盘与库存处置" }).click();
  const plan = page.getByTestId("business-plan");
  await expect(plan).toContainText("前一等长周期");
  await expect(plan).toContainText("经营周报");
  await plan.getByText("选定并继续").first().click();
  await expect(plan.getByTestId("inventory-draft")).toContainText("未提交");
  expect(reports).toBe(0);
  await plan.getByRole("button", { name: "确认生成报告草稿" }).click();
  await expect(plan.getByText("草稿已生成，前往经营报告")).toBeVisible();
  expect(reports).toBe(1);
  await plan.getByText("到库存处置继续核对").click();
  await expect(page).toHaveURL(/vehicle-disposition/);
  await expect(page.getByTestId("inventory-draft")).toContainText("未提交");
});

test("汽车业务助手等待选车后再把同一 VIN 带入理赔查询", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  let reads = 0;
  page.on("request", request => {
    if (request.url().endsWith("/agent/plan")) reads++;
  });
  await page.getByRole("button", { name: "从库存追查理赔" }).click();
  const vin = "LSVAM2026EV000107";
  const row = page.getByTestId("workflow-vehicles").getByRole("row").filter({ hasText: vin });
  await expect(row).toBeVisible();
  expect(reads).toBe(0);
  await row.getByText("选定并继续").click();
  const result = page.getByTestId("vehicle-plan");
  await expect(result).toContainText(vin);
  await expect(result).toContainText("理赔");
  await expect(page.getByTestId("inventory-review")).toContainText("完成 5/5 步");
  await expect(result.getByTestId("reflection")).toContainText("计划内查询均已完成");
  expect(reads).toBe(1);
});

test("汽车业务助手转交单车条件任务，修改目标清除申请", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  await page.getByRole("button", { name: "单车理赔与复检" }).click();
  await expect(page.getByTestId("vehicle-plan")).toContainText("1200 元");
  await expect(page.getByTestId("reflection")).toContainText("尚未执行申请");
  await page.getByRole("textbox", { name: "业务目标" }).fill("帮忙看看");
  await expect(page.getByTestId("vehicle-plan")).toHaveCount(0);
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(page.getByTestId("business-plan")).toContainText("请说明");
});

test("执行复盘区分查车失败和草稿生成", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/assistant");
  await page.getByRole("textbox", { name: "业务目标" }).fill("LSVAM2026E9999999 查车况");
  await page.getByRole("button", { name: "规划并执行查询" }).click();
  await expect(page.getByTestId("reflection")).toContainText("未找到唯一匹配车辆");
  await expect(page.getByTestId("reflection")).toContainText("完成 0 项查询");
  await expect(page.getByRole("button", { name: "确认并提交审批" })).toHaveCount(0);
});

test("智能协同按车况决定是否生成草稿，修改目标后清除旧结果", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/agent");
  await page.getByRole("tab", { name: "智能协同" }).click();
  const plan = page.getByTestId("vehicle-plan");
  const submit = plan.getByRole("button", { name: "确认并提交审批" });
  await page.getByRole("button", { name: "综合评估车况" }).click();
  await expect(plan.locator("li")).toHaveCount(3);
  await expect(plan).toContainText("上海");
  await expect(submit).toHaveCount(0);
  await page.getByRole("button", { name: "低 SOH 复检" }).click();
  await expect(plan).toContainText("1200 元");
  await expect(submit).toBeVisible();
  await plan.getByRole("button", { name: "放弃草稿" }).click();
  await expect(plan).toHaveCount(0);
  await page.getByRole("tab", { name: "发起业务" }).click();
  await page.getByTestId("agent-instruction-input").fill(
    "LSVAM2026E9000101 若 SOH 低于 85%，申请电池检测工单，预算 1200 元",
  );
  await page.getByTestId("agent-run-btn").click();
  await expect(plan).toContainText("已跳过");
  await expect(submit).toHaveCount(0);
  await page.getByTestId("plan-goal").fill("换一辆车");
  await expect(plan).toHaveCount(0);
});

test("库存任务从业务办理进入，核对依据并恢复未提交草稿", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/agent");
  await page.getByRole("tab", { name: "发起业务" }).click();
  await page.getByText(/找出库存超过 30 天/).first().click();
  const results = page.getByTestId("workflow-vehicles");
  await expect(results).toContainText("LSVAM2026EV000107");
  const choose = results.getByText("选定并继续");
  if (await choose.count()) {
    await results.getByRole("row").filter({ hasText: "LSVAM2026EV000107" }).getByText("选定并继续").click();
  }
  await expect(page.getByTestId("inventory-draft")).toContainText("未提交");
  await expect(page.locator(".pipeline .done")).toHaveCount(5);
  await page.getByRole("button", { name: /车况评估与定价/ }).first().click();
  await expect(page.locator(".policy-content")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("inventory-draft")).toContainText("未提交");
});

test("库存任务缺少车辆时补问，多车选择中断后可继续", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/vehicle-disposition");
  const input = page.getByRole("textbox", { name: "库存任务" });
  const start = page.getByRole("button", { name: "开始任务" });
  await input.fill("给这辆车调价");
  await start.click();
  await expect(page.getByText(/请先选定车辆/)).toBeVisible();
  await input.fill("分析库存满30天的车辆");
  await start.click();
  const select = page.getByTestId("workflow-vehicles").getByText("选定并继续").first();
  await expect(select).toBeVisible();
  await page.reload();
  await select.click();
  await expect(page.getByTestId("inventory-draft")).toContainText("未提交");
});

test("售后会话从成交单追问费用、选定工单并恢复电池检查", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/after-sales");
  const input = page.getByRole("textbox", { name: "车架号" });
  const answer = page.getByTestId("intake-answer");
  await input.fill("查成交单号 DEAL-2026-A006 的历史理赔");
  await input.press("Enter");
  await expect(page.getByTestId("intake-vehicle")).toContainText("LSVAM2026E9000102");
  await expect(page.getByTestId("intake-claims")).toContainText("CLM-2026-A001");
  await input.fill("它最近的维修费用是多少？");
  await input.press("Enter");
  await expect(answer).toContainText("预估费用");
  const order = (await answer.innerText()).match(/WO-[A-Z0-9-]+/)![0];
  await input.fill("工单号 " + order);
  await input.press("Enter");
  await expect(page.getByTestId("intake-vehicle")).toContainText(order);
  await input.fill("给这辆车申请电池检查");
  await input.press("Enter");
  await expect(answer).toContainText("尚未提交");
  await page.reload();
  await expect(answer).toContainText("尚未提交");
  await expect(page.getByTestId("intake-submit")).toBeDisabled();
  await expect(page.getByText(/还需补齐/)).toContainText("预估费用");
  await page.getByRole("button", { name: "清除会话" }).click();
  await page.reload();
  await expect(input).toBeVisible();
  await expect(answer).toHaveCount(0);
});

test("售后会话多车补问、偏好清除和业务线隔离", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/after-sales");
  const input = page.getByRole("textbox", { name: "车架号" });
  await input.fill("查 LSVAM2026E9000101 和 LSVAM2026E9000102 的理赔");
  await input.press("Enter");
  await expect(page.getByText(/涉及多辆车/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/涉及多辆车/)).toBeVisible();
  await page.getByRole("button", { name: "LSVAM2026E9000102" }).click();
  await expect(page.getByTestId("intake-claims")).toContainText("CLM-2026-A001");
  await page.locator("summary").filter({ hasText: "设置偏好" }).click();
  await page.locator(".preferences").getByText("理赔记录").click();
  await page.getByText("紧凑表格").click();
  await page.getByText("保存偏好", { exact: true }).click();
  await page.reload();
  await page.locator("summary").filter({ hasText: "设置偏好" }).click();
  const compact = page.getByRole("checkbox", { name: "紧凑表格" });
  await expect(compact).toBeChecked();
  await expect(page.getByRole("radio", { name: "理赔记录" })).toBeChecked();
  await page.getByText("清除偏好", { exact: true }).click();
  await expect(compact).not.toBeChecked();
  await page.reload();
  await page.locator("summary").filter({ hasText: "设置偏好" }).click();
  await expect(compact).not.toBeChecked();
  await expect(page.getByRole("radio", { name: "历史工单" })).toBeChecked();
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option", { name: "车辆保险理赔项目" }).click();
  await expect(page.getByTestId("intake-vehicle")).toHaveCount(0);
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option", { name: "汽车拍卖运营项目" }).click();
  await page.goto("/after-sales");
  await page.getByRole("button", { name: "最近维修费用" }).click();
  await expect(page.getByText(/要查看哪辆车/)).toBeVisible();
});

test("售后会话补充 VIN 后连续追问，恢复时失去权限不展示历史", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/after-sales");
  const input = page.getByRole("textbox", { name: "车架号" });
  const ask = async (text: string) => {
    await input.fill(text);
    await input.press("Enter");
  };
  await ask("查历史理赔");
  await expect(page.getByText(/要查看哪辆车/)).toBeVisible();
  await page.reload();
  await ask("LSVAM2026E9000102");
  await expect(page.getByTestId("intake-claims")).toContainText("CLM-2026-A001");
  await ask("它最近维修费用是多少");
  await expect(page.getByTestId("intake-answer")).toContainText("预估费用");
  await ask("申请电池检查");
  await expect(page.getByTestId("intake-answer")).toContainText("尚未提交");
  await page.route("**/after-sales/vehicles/**", route => route.fulfill({
    status: 403, json: { error: { code: "ACTION_FORBIDDEN", message: "权限已撤销" } },
  }));
  const denied = page.waitForResponse(r => r.url().includes("/after-sales/vehicles/") && r.status() === 403);
  await page.reload();
  await denied;
  await expect(page.getByTestId("intake-vehicle")).toHaveCount(0);
  await expect(page.getByTestId("intake-submit")).toHaveCount(0);
  await expect(page.locator(".el-alert--error")).toBeVisible();
  await page.unroute("**/after-sales/vehicles/**");
  await page.reload();
  await page.getByRole("button", { name: "最近维修费用" }).click();
  await expect(page.getByText(/要查看哪辆车/)).toBeVisible();
});

test("待办中心运营人员查看分派给自己的交割任务", async ({ page }) => {
  await loginViaUi(page, "operator_a1@automind.demo");
  await page.goto("/inbox");
  await page.getByRole("button", { name: /分派给我/ }).click();
  const row = page.getByTestId("inbox-tasks").getByRole("row").filter({ hasText: "交割跟进" }).first();
  await expect(row).toContainText("operator_a1");
  await expect(row).toContainText("我的 ·");
  await expect(row).toContainText(/待接单|已接单/);
  await expect(row).toContainText(/P[123]/);
  await expect(page.getByTestId("role-stats")).toHaveCount(0);
});

test("待办中心管理员核对岗位效率与生命周期筛选", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/inbox");
  const board = page.getByTestId("role-stats");
  await expect(board).toContainText("运营人员");
  await expect(board).toContainText("分析员");
  await expect(board).toContainText("按时率");
  await expect(page.getByTestId("inbox-tasks")).toContainText(/P[123]/);
  for (const name of ["临期催办", "升级督办"]) {
    await page.getByRole("button", { name: new RegExp(name) }).click();
    await expect(page.getByTestId("inbox-tasks")).not.toContainText("计时中");
  }
});

test("待办中心合并车辆提醒并定位处置证据", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.getByTitle("待办中心 · 未读提醒").click();
  await expect(page).toHaveURL(/\/inbox$/);
  const vehicle = "LSVAM2026EV000107";
  await page.getByRole("textbox", { name: "筛选待办" }).fill(vehicle);
  const rows = page.getByTestId("inbox-tasks").getByRole("row").filter({ hasText: vehicle });
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("SOH");
  await expect(rows).toContainText("库龄");
  await page.getByRole("button", { name: /高风险/ }).click();
  await rows.locator(".el-table__expand-icon").click();
  await expect(page.getByText(/处理记录 · 最近/)).toBeVisible();
  await rows.getByText("查看原单").click();
  await expect(page.getByTestId("disposition-vehicle")).toContainText(vehicle);
});

test("待办中心待核实交割单定位与项目切换", async ({ page }) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.getByTestId("nav-inbox").click();
  await page.getByRole("button", { name: /待核实/ }).click();
  const row = page.getByTestId("inbox-tasks").getByRole("row").filter({ hasText: "截止日尚未登记" }).first();
  const deal = await row.locator(".reference").innerText();
  await row.getByText("查看原单").click();
  await expect(page.getByRole("dialog", { name: "交割核验" })).toContainText(deal);
  await page.getByRole("dialog").getByRole("button", { name: "关闭", exact: true }).last().click();
  await page.getByTestId("nav-inbox").click();
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option", { name: "车辆保险理赔项目" }).click();
  await expect(page.getByTestId("inbox-tasks")).not.toContainText(deal);
});

test("经营驾驶舱比较边界和趋势分桶", () => {
  const period = { start: "2026-11-01", end: "2026-11-30", confirmed: true };
  const sale = { ref:"A", day:period.start, amount:"150.25", status:"completed", city:"青岛",
    brand:"甲",model:"乙",category:"ev" } satisfies Row;
  const loss = { ...sale, day:period.end, status:"unsold", amount:null };
  const current = [sale, loss];
  expect(change(current,[sale],period,period,"成交率")).toBe("-50 个百分点");
  expect(change(current,[loss],period,period,"成交金额")).toBe("基期为零");
  expect(change(current,[sale,sale],period,period,"成交量")).toBe("-50%");
  expect(change(current,[sale],period,{...period,confirmed:false},"成交量")).toBe("覆盖未确认");
  expect(timeline(current,period,false).flatMap(b => b.rows)).toEqual(current);
});

test("经营驾驶舱租户管理员只看租户预算", async ({ page }) => {
  await loginViaUi(page, "tadmin_a@automind.demo");
  await page.goto("/dashboard");
  await expect(page.getByTestId("kpi-租户日费用额度")).toBeVisible();
  await expect(page.getByTestId("kpi-项目调用")).toHaveCount(0);
  await expect(page.getByTestId("kpi-成交金额")).toHaveCount(0);
});

test("经营驾驶舱联动筛选、下钻和 CSV 对账", async ({ page }, info) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.getByTestId("nav-dashboard").click();
  const board = page.getByTestId("dashboard");
  await expect(board.getByTestId("kpi-成交金额")).toBeVisible();
  await page.screenshot({ path: info.outputPath("overview.png") });
  await board.getByLabel("城市", { exact: true }).selectOption("上海");
  await board.getByLabel("品牌", { exact: true }).selectOption("星辰汽车");
  await board.getByLabel("车型", { exact: true }).selectOption("AM-E9 2026款 长续航版");
  await board.getByTestId("kpi-成交金额").click();
  const rows = page.getByTestId("board-rows");
  await expect(rows).toContainText("DEAL-2026-A001");
  const pending = page.waitForEvent("download");
  await page.getByRole("button", { name: "导出明细 CSV" }).click();
  const file = await pending;
  const chunks: Buffer[] = [];
  for await (const part of await file.createReadStream()) chunks.push(part);
  const records = Buffer.concat(chunks).toString("utf8").trim().split("\r\n").slice(1);
  expect(records.length).toBeGreaterThan(0);
  await expect(rows.locator("tbody tr")).toHaveCount(records.length);
  const total = records.reduce((sum, line) => {
    const cells = line.slice(1,-1).split('","');
    expect(cells.slice(2,5)).toEqual(["上海","星辰汽车","AM-E9 2026款 长续航版"]);
    expect(cells[6]).toEqual("成交");
    return sum + Number(cells[7]);
  }, 0);
  await expect(board.getByTestId("kpi-成交金额")).toContainText(total.toLocaleString("zh-CN"));
  await page.keyboard.press("Escape");
  for (const [tab, heading] of [["库存与新能源","新能源 SOH 分布"],["区域排行","城市成交率"],
    ["售后与交割","交割进度"],["AI 使用","每日 Token"]]) {
    await board.getByRole("button", { name: tab, exact: true }).click();
    await expect(board.getByRole("heading", { name: heading })).toBeVisible();
  }
  await expect(board.getByText(/预算仅限/)).toBeVisible();
});

test("经营驾驶舱空周期、全屏、项目切换和手机窄屏", async ({ page }, info) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.goto("/dashboard");
  const board = page.getByTestId("dashboard");
  await expect(board.getByTestId("kpi-成交率")).toBeVisible();
  await board.getByRole("button", { name: "全屏", exact: true }).click();
  await board.getByRole("button", { name: "退出全屏" }).click();
  await board.getByLabel("起始日期").fill("2026-12-12");
  await board.getByLabel("结束日期").fill("2026-12-12");
  await expect(board.getByTestId("kpi-成交率")).toContainText("—");
  await expect(board.getByText("本期暂无记录")).toBeVisible();
  await expect(board.getByRole("button", { name: "导出 CSV" })).toBeDisabled();
  await board.getByText("重置", { exact: true }).click();
  await board.getByLabel("城市", { exact: true }).selectOption("上海");
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option", { name: "车辆保险理赔项目" }).click();
  await expect(board.getByLabel("城市", { exact: true })).toHaveValue("");
  await expect(board.getByTestId("kpi-当前库存").locator("strong")).toHaveText("0");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: info.outputPath("mobile.png") });
  const box = await board.boundingBox();
  expect(box!.width).toBeGreaterThan(300);
  expect(box!.x + box!.width).toBeLessThanOrEqual(390);
  expect(await board.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
});

test("经营决策拆分拍卖贡献并追溯车辆", async ({ page }, info) => {
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.getByTestId("nav-dashboard").click();
  await page.getByRole("button", { name: "经营决策", exact: true }).click();
  const groups = page.getByTestId("contributions");
  await expect(groups).toContainText("上海");
  await page.screenshot({ path: info.outputPath("insights.png") });
  await groups.getByRole("row").filter({ hasText:"上海" }).getByText("查看单据").click();
  await expect(page.getByTestId("insight-evidence")).toContainText("DEAL-2026-A001");
  await expect(page.getByTestId("insight-evidence")).toContainText("LSVAM2026E9000101");
  await page.keyboard.press("Escape");
  await page.getByRole("radiogroup", { name:"拆分维度" }).getByText("品牌").click();
  await expect(groups).toContainText("星辰汽车");
  await page.getByRole("radiogroup", { name:"拆分维度" }).getByText("车型").click();
  await expect(groups).toContainText("AM-E9");
  await page.getByTestId("insight-claims").click();
  await expect(groups).toContainText("AM-E9");
  await page.getByTestId("insight-stock").click();
  await expect(page.getByText("缺期末快照").first()).toBeVisible();
  await page.getByRole("button", { name:"记录采纳情况" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button",{ name:"确认记录" })).toBeDisabled();
  await dialog.getByPlaceholder("记录本次采取的措施").fill("补核昨日盘点");
  await expect(dialog.getByRole("button",{ name:"确认记录" })).toBeEnabled();
  await dialog.getByText("取消",{exact:true}).click();
});

test("经营决策风险证据与切换项目清除", async ({ page },info) => {
  await loginViaUi(page,"padmin_a1@automind.demo");
  await page.goto("/insights");
  const vin="LSVAM2026EV000107";
  const risks=page.getByTestId("risks");
  await page.getByLabel("搜索库存风险").fill(vin);
  await expect(risks).toContainText(vin);
  await risks.locator(".el-table__expand-icon").click();
  await expect(risks).toContainText("可比成交");
  await risks.getByText("查看车辆证据").click();
  await expect(page.getByTestId("disposition-vehicle")).toContainText(vin);
  await page.getByTestId("nav-insights").click();
  await expect(risks).toContainText(vin);
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option", { name:"车辆保险理赔项目" }).click();
  await expect(risks).toContainText("没有匹配");
  await expect(risks).not.toContainText(vin);
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({ path: info.outputPath("mobile.png") });
  expect(await page.locator(".insights").evaluate(el => el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
});

test("经营报告生成周报、下载三个格式并切换项目", async ({ page }, info) => {
  await loginViaUi(page,"padmin_a1@automind.demo");
  await page.getByTestId("nav-reports").click();
  await page.getByRole("button",{name:"生成草稿"}).click();
  const preview=page.getByTestId("report-preview");
  await expect(preview).toContainText("经营周报");
  await expect(preview).toContainText("成交率");
  await expect(preview).toContainText("数据来源与口径");
  await page.screenshot({path:info.outputPath("reports.png")});
  for (const [name,ext] of [["Markdown","md"],["Excel","xlsx"],["PDF","pdf"]]) {
    const ready=page.waitForEvent("download");
    await preview.getByRole("button",{name,exact:true}).click();
    const file=await ready;
    expect(file.suggestedFilename()).toMatch(new RegExp("[.]"+ext+"$"));
    expect(await file.failure()).toBeNull();
  }
  const ref=await preview.getByText(/报告编号/).innerText();
  await page.setViewportSize({width:390,height:844});
  expect(await page.locator(".reports").evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
  await page.setViewportSize({width:1400,height:900});
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option",{name:"车辆保险理赔项目"}).click();
  await expect(page.getByText(ref)).toHaveCount(0);
});


test("企业接入检查批次预览、无效数据和跨业务线清理", async ({page},info)=>{
  await loginViaUi(page,"padmin_a1@automind.demo");
  await page.getByTestId("nav-enterprise").click();
  const view=page.locator(".enterprise");
  await expect(view).toContainText("同步台账");
  await page.getByRole("button",{name:"导入批次"}).click();
  const dialog=page.getByRole("dialog");
  const submit=dialog.getByRole("button",{name:"确认同步"});
  await expect(submit).toBeDisabled();
  await dialog.getByRole("textbox").fill(JSON.stringify({
    version:"1",first:1,rows:[{stream:"dms.vehicle",external_id:"INVALID"}]
  }));
  await expect(dialog).toContainText("来源 dms.vehicle");
  let attempts=0;
  await page.route("**/enterprise/sync",async route=>{
    if(++attempts===1)await route.fulfill({status:503,body:""});
    else await route.continue();
  });
  const response=page.waitForResponse(r=>r.url().endsWith("/enterprise/sync") && r.status()!==503);
  await submit.click();
  expect((await response).status()).toBe(422);
  expect(attempts).toBe(2);
  await expect(dialog.locator(".el-alert")).toBeVisible();
  await dialog.getByText("取消",{exact:true}).click();
  await page.getByTestId("project-switcher").click();
  await page.getByRole("option",{name:"车辆保险理赔项目"}).click();
  await expect(view).toContainText("同步台账");
  await page.getByRole("button",{name:"导入批次"}).click();
  await expect(dialog.getByRole("textbox")).toHaveValue("");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await page.screenshot({path:info.outputPath("enterprise.png")});
  await page.setViewportSize({width:390,height:844});
  expect(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
});

test("企业接入分析员仅有本人消息入口",async({page})=>{
  await loginViaUi(page,"analyst_a1_1@automind.demo");
  await page.getByTestId("nav-enterprise").click();
  await expect(page.getByRole("button",{name:"按当前权限拉取"})).toBeVisible();
  await expect(page.getByRole("button",{name:"导入批次"})).toHaveCount(0);
});


async function waitForDocPublishedVersion(
  page: Page,
  title: string,
  expectedVersionText: string,
): Promise<void> {
  const row = page.locator("tr", { hasText: title }).first();
  await expect(row).toBeVisible();
  await expect(row.getByTestId("published-version-cell").filter({ hasText: expectedVersionText }))
    .toBeVisible({ timeout: 30_000 });
}

test("制度更新人工发布与历史对比", async ({ page, baseURL }) => {
  test.skip(!["http://127.0.0.1:28080", "http://127.0.0.1:35880"].includes(baseURL ?? ""), "仅用于本机演示和隔离验收环境");
  const title = "F7_演示修订_" + RUN_ID;
  await loginViaUi(page, "padmin_a1@automind.demo");
  await page.getByTestId("nav-knowledge").click();
  await page.getByTestId("upload-doc-btn").click();
  const first = "质保理赔付款限3个工作日，违约金800元。\n需提交2份材料。\n适用范围：上海。";
  await page.getByTestId("upload-file-input").setInputFiles({
    name: title + ".md", mimeType: "text/markdown", buffer: Buffer.from(first),
  });
  await fillField(page, "upload-title-input", title);
  await fillField(page, "upload-display-name-input", title);
  await fillField(page, "upload-category-input", "质保政策");
  await fillField(page, "upload-tags-input", "地区:上海,车型:全车型");
  await page.getByTestId("upload-submit-btn").click();
  const row = page.locator("tr", { hasText: title }).first();
  try {
    await waitForDocPublishedVersion(page, title, "v1");
    await page.getByTestId("nav-policies").click();
    await page.getByPlaceholder("搜索制度、知识库、分类或标签").fill(title);
    await row.getByText("对比与修订").click();
    const drawer = page.locator(".el-drawer");
    const editor = drawer.getByPlaceholder("制度正文");
    await expect(editor).toHaveValue(first);
    await editor.fill(first.replace("3个", "5个").replace("2份", "4份").replace("上海", "全国"));
    await drawer.getByPlaceholder("车型:全车型,地区:上海").fill("地区:全国,车型:全车型");
    await drawer.getByText("预览变更与影响").click();
    await expect(drawer.locator(".summary")).toContainText("期限");
    await expect(drawer.locator(".summary")).toContainText("材料");
    await expect(drawer.getByText("确认发布新版本")).toBeDisabled();
    await drawer.getByText("已核实条款、有效期、冲突及受影响案件").click();
    await expect(row).toContainText("V1");
    await drawer.getByText("确认发布新版本").click();
    await page.locator(".el-message-box__btns .el-button--primary").click();
    await expect(row).toContainText("V2", { timeout: 35000 });
    await row.getByText("对比与修订").click();
    await expect(drawer.getByPlaceholder("制度正文")).toHaveValue(/限5个工作日/);
    await drawer.getByText("历史对比").click();
    await drawer.getByText("预览变更与影响").click();
    await expect(drawer.locator(".points")).toContainText("3个工作日");
    await expect(drawer.locator(".points")).toContainText("5个工作日");
    await expect(drawer.locator(".points")).toContainText("4份材料");
    await page.keyboard.press("Escape");
    await page.getByTestId("nav-claims").click();
    await page.locator("tr", { hasText: "CLM-2026-A001" }).getByText("看详情").click();
    await drawer.getByPlaceholder("适用地区，如上海").fill("上海");
    await drawer.getByRole("button", { name: "匹配政策" }).click();
    const reference = drawer.locator("details").filter({ hasText: title }).first();
    await expect(reference).toContainText("V2");
    await expect(reference).toContainText("限5个工作日");
    await expect(reference).not.toContainText("限3个工作日");
  } finally {
    await page.goto("/knowledge");
    await row.getByTestId("withdraw-doc-btn").click({ timeout: 12000 });
    await page.getByTestId("withdraw-step-checkbox").click();
    await page.getByTestId("withdraw-confirm-submit").click();
    await expect(row.getByTestId("withdraw-doc-btn")).toHaveCount(0);
  }
});

test.describe("M4 Enterprise Frontend E2E Suite", () => {
  let analystIdA1_2: string | null = null;
  let adminAContext: BrowserContext | null = null;
  let tenantBDocId: string | null = null;
  let tenantBDocRevision = 1;
  let tenantBId: string | null = null;
  let tenantBProjectId: string | null = null;

  test.afterAll(async ({ browser, baseURL }) => {
    // Best-effort restore analyst_a1_2 membership and clean Tenant B test doc for repeatable runs
    const ctx = await browser.newContext({ baseURL });
    const page = await ctx.newPage();
    try {
      if (analystIdA1_2) {
        await loginViaUi(page, "padmin_a1@automind.demo");
        await page.getByTestId("nav-members").click();
        await page.waitForURL("**/members");
        const alreadyPresent = await page
          .locator("tr", { hasText: "analyst_a1_2@automind.demo" })
          .count();
        if (alreadyPresent === 0) {
          await page.getByTestId("add-project-member-btn").click();
          const selectInput = page.getByTestId("project-member-user-select");
          if ((await selectInput.count()) > 0) {
            await selectInput.locator("input").first().fill(analystIdA1_2);
            await selectInput.locator("input").first().press("Enter");
          } else {
            await fillField(page, "project-member-user-input", analystIdA1_2);
          }
          await page.getByTestId("save-project-member-btn").click();
          await expect(page.locator("tr", { hasText: "analyst_a1_2@automind.demo" })).toBeVisible();
        }
      }
      if (tenantBDocId && tenantBId && tenantBProjectId) {
        const bCtx = await browser.newContext({ baseURL });
        const bPage = await bCtx.newPage();
        try {
          await loginViaUi(bPage, "padmin_b1@automind.demo");
          await bPage.getByTestId("nav-knowledge").click();
          await bPage.waitForURL("**/knowledge");
          const bRow = bPage.locator("tr", { hasText: DOC_TITLE });
          if ((await bRow.count()) > 0 && (await bRow.getByTestId("withdraw-doc-btn").count()) > 0) {
            await bRow.getByTestId("withdraw-doc-btn").click();
            await bPage.getByTestId("withdraw-step-checkbox").click();
            await bPage.getByTestId("withdraw-confirm-submit").click();
          }
        } finally {
          await bCtx.close();
        }
      }
    } finally {
      await ctx.close();
    }
  });

  test("Full M4.6 enterprise workflow: upload, versioning, scanned failure, table citation, tenant isolation, withdraw masking & live revocation", async ({
    browser,
    baseURL,
  }) => {
    const cacheHeadersObserved: string[] = [];

    const operatorContext = await browser.newContext({ baseURL });
    const operatorPage = await operatorContext.newPage();

    operatorPage.on("response", (resp) => {
      if (resp.url().includes("/api/v1/") && !resp.url().includes("/auth/login")) {
        const cc = resp.headers()["cache-control"] ?? "";
        cacheHeadersObserved.push(cc);
      }
    });

    // 1. Keyboard-accessible login (Tab/Enter) + Cache-Control + no localStorage tokens
    await loginViaUi(operatorPage, "operator_a1@automind.demo", true);
    const localKeys = await operatorPage.evaluate(() => Object.keys(window.localStorage));
    expect(localKeys).toEqual([]);

    // 2. Operator A uploads v1 with Markdown table
    await operatorPage.getByTestId("nav-knowledge").click();
    await operatorPage.waitForURL("**/knowledge");
    await operatorPage.getByTestId("upload-doc-btn").click();
    await expect(operatorPage.getByTestId("upload-file-input")).toBeVisible();

    const v1Markdown = Buffer.from(
      `# 附表条款\n\n| 车型编号 | 拍卖交割保证金 | 过户时限 | 备注 |\n| --- | --- | --- | --- |\n| ${MODEL_CODE} | 1800元 | 48小时 | 首版生效 |\n`,
      "utf-8",
    );
    await operatorPage.getByTestId("upload-file-input").setInputFiles({
      name: `${DOC_TITLE}_v1.md`,
      mimeType: "text/markdown",
      buffer: v1Markdown,
    });
    await fillField(operatorPage, "upload-title-input", DOC_TITLE);
    await fillField(operatorPage, "upload-display-name-input", DOC_TITLE);
    await fillField(operatorPage, "upload-category-input", "拍卖交割制度");
    await fillField(operatorPage, "upload-tags-input", `${MODEL_CODE}, 交割保证金`);
    const uploadReqPromise = operatorPage.waitForRequest(
      (req) => req.method() === "POST" && req.url().includes("/documents"),
    );
    await operatorPage.getByTestId("upload-submit-btn").click();
    const uploadReq = await uploadReqPromise;
    expect(uploadReq.headers()["idempotency-key"]).toBeTruthy();

    await waitForDocPublishedVersion(operatorPage, DOC_TITLE, "v1");

    // Verify all protected API calls so far had Cache-Control: no-store
    expect(cacheHeadersObserved.length).toBeGreaterThan(0);
    for (const cc of cacheHeadersObserved) {
      expect(cc.toLowerCase()).toContain("no-store");
    }

    // 3. Analyst A (analyst_a1_2) queries & opens Table Citation Drawer + Esc accessibility
    const analystAContext = await browser.newContext({ baseURL });
    const analystAPage = await analystAContext.newPage();

    await loginViaUi(analystAPage, "analyst_a1_2@automind.demo");
    await analystAPage.getByTestId("nav-qa").click();
    await analystAPage.waitForURL("**/qa");

    await fillField(
      analystAPage,
      "qa-question-input",
      `${MODEL_CODE} 拍卖交割保证金是多少？`,
    );
    const queryReqPromise = analystAPage.waitForRequest(
      (req) => req.method() === "POST" && req.url().includes("/query"),
    );
    await analystAPage.getByTestId("qa-send-btn").click();
    const queryReq = await queryReqPromise;
    expect(queryReq.headers()["idempotency-key"]).toBeTruthy();

    const firstAssistantBubble = analystAPage.getByTestId("active-assistant-bubble").last();
    await expect(firstAssistantBubble).toContainText(/1800\s*元/, { timeout: 30_000 });

    const firstChip = firstAssistantBubble.getByTestId("citation-chip").first();
    await expect(firstChip).toContainText("v1");
    await firstChip.click();

    const drawer = analystAPage.getByTestId("citation-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer.getByTestId("drawer-version-tag")).toContainText("v1");
    await expect(drawer.getByTestId("drawer-chunk-content").locator("table")).toContainText(
      /1800\s*元/,
    );

    // Keyboard Escape closes drawer
    await analystAPage.keyboard.press("Escape");
    await expect(drawer).toBeHidden();

    // 4. Operator A uploads v2 (2600元) + v3 scanned PDF failing asynchronously while v2 stays live
    const docRowOp = operatorPage.locator("tr", { hasText: DOC_TITLE }).first();
    await docRowOp.getByTestId("upload-new-version-btn").click();
    const v2Markdown = Buffer.from(
      `# 附表条款\n\n| 车型编号 | 拍卖交割保证金 | 过户时限 | 备注 |\n| --- | --- | --- | --- |\n| ${MODEL_CODE} | 2600元 | 36小时 | 第二版调价 |\n`,
      "utf-8",
    );
    await operatorPage.getByTestId("upload-file-input").setInputFiles({
      name: `${DOC_TITLE}_v2.md`,
      mimeType: "text/markdown",
      buffer: v2Markdown,
    });
    await operatorPage.getByTestId("upload-submit-btn").click();
    await waitForDocPublishedVersion(operatorPage, DOC_TITLE, "v2");

    // Upload v3 scanned image PDF
    await docRowOp.getByTestId("upload-new-version-btn").click();
    await operatorPage.getByTestId("upload-file-input").setInputFiles({
      name: `${DOC_TITLE}_v3_scanned.pdf`,
      mimeType: "application/pdf",
      buffer: buildScannedImagePdfBuffer(),
    });
    await operatorPage.getByTestId("upload-submit-btn").click();

    // Verify published stays v2, while scanned PDF routes to SCANNED_PDF_UNSUPPORTED or OCR_REVIEW_REQUIRED
    await expect(docRowOp.getByTestId("job-error-guidance")).toContainText(
      /扫描版|人工校对|SCANNED_PDF_UNSUPPORTED|OCR_REVIEW_REQUIRED/,
      { timeout: 30_000 },
    );
    await expect(docRowOp.getByTestId("published-version-cell")).toContainText("v2");
    await expect(docRowOp.getByTestId("retry-job-btn")).toBeVisible();

    // Analyst A queries updated rule -> gets 2600元 (v2) and sees "历史版本" when inspecting v1
    await fillField(
      analystAPage,
      "qa-question-input",
      `${MODEL_CODE} 拍卖交割保证金最新标准是多少？`,
    );
    await analystAPage.getByTestId("qa-send-btn").click();
    const secondAssistantBubble = analystAPage.getByTestId("active-assistant-bubble").last();
    await expect(secondAssistantBubble).toContainText(/2600\s*元/, { timeout: 30_000 });
    await expect(secondAssistantBubble.getByTestId("citation-chip").first()).toContainText("v2");

    // Click old v1 citation chip in message 1 -> drawer shows v1 and "历史版本" badge
    const oldV1Chip = analystAPage.getByTestId("active-assistant-bubble").first().getByTestId("citation-chip").first();
    await oldV1Chip.click();
    await expect(analystAPage.getByTestId("drawer-version-tag")).toContainText("v1");
    await expect(analystAPage.getByTestId("history-version-badge")).toBeVisible();
    await analystAPage.keyboard.press("Escape");

    // 5. Tenant B same-named document isolation
    const adminBContext = await browser.newContext({ baseURL });
    const adminBPage = await adminBContext.newPage();
    adminBPage.on("response", async (resp) => {
      if (resp.request().method() === "POST" && resp.url().includes("/documents") && resp.status() === 202) {
        try {
          const json = (await resp.json()) as {
            data?: { document?: { id: string; tenant_id: string; project_id: string; revision: number } };
          };
          if (json.data?.document) {
            tenantBDocId = json.data.document.id;
            tenantBId = json.data.document.tenant_id;
            tenantBProjectId = json.data.document.project_id;
            tenantBDocRevision = json.data.document.revision;
          }
        } catch {
          // ignore
        }
      }
    });

    await loginViaUi(adminBPage, "padmin_b1@automind.demo");
    await adminBPage.getByTestId("nav-knowledge").click();
    await adminBPage.waitForURL("**/knowledge");
    await adminBPage.getByTestId("upload-doc-btn").click();
    const tenantBMarkdown = Buffer.from(
      `# 附表条款\n\n| 车型编号 | 拍卖交割保证金 | 过户时限 | 备注 |\n| --- | --- | --- | --- |\n| ${MODEL_CODE} | 9900元 | 72小时 | 租户B专属标准 |\n`,
      "utf-8",
    );
    await adminBPage.getByTestId("upload-file-input").setInputFiles({
      name: `${DOC_TITLE}_tenant_b.md`,
      mimeType: "text/markdown",
      buffer: tenantBMarkdown,
    });
    await fillField(adminBPage, "upload-title-input", DOC_TITLE);
    await fillField(adminBPage, "upload-display-name-input", DOC_TITLE);
    await adminBPage.getByTestId("upload-submit-btn").click();
    await waitForDocPublishedVersion(adminBPage, DOC_TITLE, "v1");

    const analystBContext = await browser.newContext({ baseURL });
    const analystBPage = await analystBContext.newPage();
    await loginViaUi(analystBPage, "analyst_b1@automind.demo");
    await analystBPage.getByTestId("nav-qa").click();
    await analystBPage.waitForURL("**/qa");
    await fillField(
      analystBPage,
      "qa-question-input",
      `${MODEL_CODE} 拍卖交割保证金是多少？`,
    );
    await analystBPage.getByTestId("qa-send-btn").click();
    const bBubble = analystBPage.getByTestId("active-assistant-bubble").last();
    await expect(bBubble).toContainText(/9900\s*元/, { timeout: 30_000 });
    await expect(bBubble).not.toContainText(/2600\s*元/);
    await analystBContext.close();
    await adminBContext.close();

    // 6. Admin A withdraws document -> old QA masked & follow-up does not leak
    adminAContext = await browser.newContext({ baseURL });
    const adminAPage = await adminAContext.newPage();
    await loginViaUi(adminAPage, "padmin_a1@automind.demo");
    await adminAPage.getByTestId("nav-knowledge").click();
    await adminAPage.waitForURL("**/knowledge");
    const adminDocRow = adminAPage.locator("tr", { hasText: DOC_TITLE }).first();
    await adminDocRow.getByTestId("withdraw-doc-btn").click();
    await adminAPage.getByTestId("withdraw-step-checkbox").click();
    await adminAPage.getByTestId("withdraw-confirm-submit").click();
    await expect(adminDocRow.getByTestId("doc-status-tag")).toContainText("已撤下");

    // Analyst A refreshes conversation -> old bubbles strictly masked
    await analystAPage.getByTestId("refresh-messages-btn").click();
    const masks = analystAPage.getByTestId("withdrawn-message-mask");
    await expect(masks).toHaveCount(2);
    await expect(masks.first()).toContainText("该回答引用的业务制度已被管理员撤下，内容已隐藏");
    const threadText = await analystAPage.locator(".qa-thread").innerText();
    expect(threadText).not.toMatch(/1800\s*元/);
    expect(threadText).not.toMatch(/2600\s*元/);
    await expect(analystAPage.getByTestId("citation-chip")).toHaveCount(0);

    // Follow-up in same conversation refuses cleanly with zero leakage
    await fillField(
      analystAPage,
      "qa-question-input",
      `${MODEL_CODE} 拍卖交割保证金和过户时限是多少？`,
    );
    await analystAPage.getByTestId("qa-send-btn").click();
    const refusalBubble = analystAPage.getByTestId("insufficient-evidence-bubble").last();
    await expect(refusalBubble).toBeVisible({ timeout: 30_000 });
    await expect(refusalBubble).not.toContainText(/1800\s*元/);
    await expect(refusalBubble).not.toContainText(/2600\s*元/);

    // 7. Admin A removes analyst_a1_2 -> immediate lockout & eviction
    adminAPage.on("response", async (resp) => {
      if (resp.request().method() === "GET" && resp.url().includes("/members")) {
        try {
          const json = (await resp.json()) as {
            data?: { items?: Array<{ email: string; user_id: string }> };
          };
          const found = json.data?.items?.find((m) => m.email === "analyst_a1_2@automind.demo");
          if (found) analystIdA1_2 = found.user_id;
        } catch {
          // ignore
        }
      }
    });

    await adminAPage.getByTestId("nav-members").click();
    await adminAPage.waitForURL("**/members");
    const memberRow = adminAPage.locator("tr", { hasText: "analyst_a1_2@automind.demo" }).first();
    await expect(memberRow).toBeVisible();
    // Verify no global user disable button exists
    await expect(adminAPage.locator("body")).not.toContainText("停用全局账号");

    await memberRow.getByTestId("remove-project-member-btn").click();
    await adminAPage.locator(".el-message-box__btns .el-button--primary").click();
    await expect(adminAPage.locator("tr", { hasText: "analyst_a1_2@automind.demo" })).toHaveCount(0);

    // Back in Analyst A context: next API action triggers immediate revocation & eviction
    await fillField(analystAPage, "qa-question-input", "验证撤权后提问");
    await analystAPage.getByTestId("qa-send-btn").click();
    await analystAPage.waitForURL("**/workspace");
    await expect(analystAPage.getByTestId("revocation-banner")).toBeVisible();
    await expect(analystAPage.getByTestId("nav-qa")).toHaveCount(0);

    // Verify logout + Back button does not show sensitive views
    await analystAPage.getByTestId("user-menu-btn").click();
    await analystAPage.getByTestId("logout-btn").click();
    await analystAPage.waitForURL("**/login");
    await analystAPage.goBack();
    await expect(analystAPage).toHaveURL(/\/login/);

    // 8. Audit & AI Governance quick check
    await adminAPage.getByTestId("nav-audit").click();
    await adminAPage.waitForURL("**/audit");
    await expect(adminAPage.getByTestId("project-audit-table")).toBeVisible();

    await adminAPage.getByTestId("nav-ai-settings").click();
    await adminAPage.waitForURL("**/ai-settings");
    await expect(adminAPage.getByTestId("open-ai-confirm-btn")).toBeVisible();

    await operatorContext.close();
    await analystAContext.close();
    await adminAContext.close();
    expect(tenantBDocRevision).toBeGreaterThanOrEqual(1);
  });
});
