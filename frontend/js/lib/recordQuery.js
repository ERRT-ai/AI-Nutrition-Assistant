const METRICS = {
  calories: { column: "total_calories", label: { zh: "热量", en: "Calories" }, unit: "kcal" },
  sugar: { column: "total_sugar_g", label: { zh: "糖", en: "Sugar" }, unit: "g" },
  sodium: { column: "total_sodium_mg", label: { zh: "钠", en: "Sodium" }, unit: "mg" },
};
const PAGE_SIZE = 250;

export function recordedAmount(value) {
  if (typeof value !== "number" && (typeof value !== "string" || !value.trim())) {
    return null;
  }
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

export async function readSavedReportTotals(supabase, userId, plan) {
  if (!userId || !plan.metrics.length || plan.metrics.some((metric) => !Object.hasOwn(METRICS, metric))) {
    throw new Error("Invalid saved-report query.");
  }

  const columns = plan.metrics.map((metric) => METRICS[metric].column);
  const totals = Object.fromEntries(plan.metrics.map((metric) => [metric, { sum: 0, count: 0 }]));
  let mealCount = 0;
  let afterId = null;

  // Keyset pagination also works when the server caps responses below PAGE_SIZE.
  for (;;) {
    let query = supabase
      .from("reports")
      .select(["id", ...columns].join(","))
      .eq("user_id", userId)
      .eq("status", "final")
      .gte("report_date", plan.start_date)
      .lte("report_date", plan.end_date)
      .order("id", { ascending: true })
      .limit(PAGE_SIZE);
    if (afterId !== null) query = query.gt("id", afterId);

    const { data, error } = await query;
    if (error) throw new Error("Could not read saved meals.");
    if (!data?.length) break;

    for (const meal of data) {
      mealCount += 1;
      for (const metric of plan.metrics) {
        const amount = recordedAmount(meal[METRICS[metric].column]);
        if (amount !== null) {
          totals[metric].sum += amount;
          totals[metric].count += 1;
        }
      }
    }
    const pageEnd = data.at(-1).id;
    if (typeof pageEnd !== "string" || pageEnd === afterId) {
      throw new Error("Could not finish reading saved meals.");
    }
    afterId = pageEnd;
  }

  return { mealCount, totals };
}

export function formatSavedReportTotals(plan, { mealCount, totals }) {
  const zh = plan.language === "zh";
  const dates = plan.start_date === plan.end_date
    ? plan.start_date
    : [plan.start_date, plan.end_date].join(zh ? " 至 " : " to ");
  if (!mealCount) {
    return zh ? `${dates} 没有已保存的餐食记录。` : `No saved meals for ${dates}.`;
  }

  const numbers = new Intl.NumberFormat(zh ? "zh-CN" : "en-US", { maximumFractionDigits: 2 });
  const summary = zh
    ? `${dates} 已记录 ${mealCount} 餐。`
    : `${dates} includes ${mealCount} saved ${mealCount === 1 ? "meal" : "meals"}.`;
  const values = plan.metrics.map((key) => {
    const { label, unit } = METRICS[key];
    const { sum, count } = totals[key];
    if (!count) {
      return zh ? `${label.zh}暂无数据。` : `No ${label.en.toLowerCase()} data.`;
    }
    const amount = `${numbers.format(sum)} ${unit}`;
    const coverage = count === mealCount ? "" : (
      zh ? `（仅 ${count}/${mealCount} 餐有数据）` : ` (data for ${count}/${mealCount} meals)`
    );
    return zh ? `${label.zh}约 ${amount}${coverage}。` : `${label.en} about ${amount}${coverage}.`;
  });
  return [summary, ...values].join(zh ? "" : " ");
}
