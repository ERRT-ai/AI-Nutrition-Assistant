import assert from "node:assert/strict";
import { test } from "node:test";
import { formatSavedReportTotals, readSavedReportTotals, recordedAmount } from "../js/lib/recordQuery.js";

const RECORDS = [
  { id: "a", user_id: "me", status: "final", report_date: "2026-11-26", total_sugar_g: 12, total_sodium_mg: 500 },
  { id: "b", user_id: "me", status: "final", report_date: "2026-11-27", total_sugar_g: "5", total_sodium_mg: 100 },
  { id: "c", user_id: "me", status: "final", report_date: "2026-11-28", total_sugar_g: "8.5", total_sodium_mg: null },
  { id: "d", user_id: "me", status: "final", report_date: "2026-11-29", total_sugar_g: 0, total_sodium_mg: 400 },
  { id: "e", user_id: "another", status: "final", report_date: "2026-11-29", total_sugar_g: 99, total_sodium_mg: 9999 },
  { id: "f", user_id: "me", status: "draft", report_date: "2026-11-29", total_sugar_g: 99, total_sodium_mg: 9999 },
];
const PLAN = { start_date: "2026-11-27", end_date: "2026-11-29", metrics: ["sugar", "sodium"], language: "zh" };

function fixtureClient(records, { error = null, maxRows = 1 } = {}) {
  return {
    from(table) {
      assert.equal(table, "reports");
      const filters = [];
      let columns;
      return {
        select(value) { columns = value.split(","); return this; },
        eq(key, value) { filters.push((row) => row[key] === value); return this; },
        gte(key, value) { filters.push((row) => row[key] >= value); return this; },
        lte(key, value) { filters.push((row) => row[key] <= value); return this; },
        gt(key, value) { filters.push((row) => row[key] > value); return this; },
        order(key, { ascending }) { assert.equal(key, "id"); assert.equal(ascending, true); return this; },
        limit(rows) { assert.ok(rows >= maxRows); return this; },
        then(resolve) {
          const data = records
            .filter((row) => filters.every((matches) => matches(row)))
            .slice(0, maxRows)
            .map((row) => Object.fromEntries(columns.map((key) => [key, row[key]])));
          resolve({ data, error });
        },
      };
    },
  };
}

test("summarizes only saved reports in the authenticated user's date range", async () => {
  const result = await readSavedReportTotals(fixtureClient(RECORDS), "me", PLAN);
  assert.deepEqual(result, { mealCount: 3, totals: { sugar: { sum: 13.5, count: 3 }, sodium: { sum: 500, count: 2 } } });
  const text = formatSavedReportTotals(PLAN, result);
  assert.match(text, /2026-11-27 至 2026-11-29 已记录 3 餐/);
  assert.match(text, /糖约 13.5 g/);
  assert.match(text, /钠约 500 mg（仅 2\/3 餐有数据）/);
});

test("distinguishes no reports, missing nutrients and a recorded zero", async () => {
  const empty = await readSavedReportTotals(fixtureClient([]), "me", PLAN);
  assert.match(formatSavedReportTotals(PLAN, empty), /没有已保存的餐食/);
  const result = await readSavedReportTotals(fixtureClient([{
    id: "g", user_id: "me", status: "final", report_date: "2026-11-29",
    total_sugar_g: 0, total_sodium_mg: null,
  }]), "me", PLAN);
  assert.match(formatSavedReportTotals(PLAN, result), /糖约 0 g/);
  assert.match(formatSavedReportTotals(PLAN, result), /钠暂无数据/);
  for (const value of [null, undefined, "", " ", false, Infinity, -1]) {
    assert.equal(recordedAmount(value), null);
  }
});

test("a database failure propagates as a tool failure", async () => {
  await assert.rejects(
    readSavedReportTotals(fixtureClient(RECORDS, { error: { message: "network interrupted" } }), "me", PLAN),
    /Could not read saved meals/,
  );
});

test("carries LangGraph's query memory through two live API turns and the report tool", {
  skip: !process.env.PLATEWISE_TEST_API,
}, async () => {
  const call = async (text, memory = null) => {
    const response = await fetch(`${process.env.PLATEWISE_TEST_API}/chat-turn`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_text: text, profile: {}, record_date: "2026-11-29", record_memory: memory }),
    });
    assert.equal(response.status, 200);
    return response.json();
  };
  const client = fixtureClient(RECORDS);
  const first = await call("最近三天的糖和钠分别多少？");
  assert.equal((await readSavedReportTotals(client, "me", first.record_query)).mealCount, 3);
  const second = await call("那昨天呢？", first.record_memory);
  const reply = formatSavedReportTotals(second.record_query, await readSavedReportTotals(client, "me", second.record_query));
  assert.match(reply, /2026-11-28 已记录 1 餐/);
  assert.match(reply, /糖约 8.5 g/);
  assert.match(reply, /钠暂无数据/);
});
