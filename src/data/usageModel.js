export function formatUsd(value) {
  if (value === null) return '价格未核验';
  const amount = Number.isFinite(Number(value)) ? Number(value) : 0;
  return `$${amount.toFixed(4)}`;
}

export function buildUsageView(summary, reconciliation) {
  const safe = summary || {};
  return {
    totalCalls: safe.total_calls || 0,
    totalTokens: safe.text?.total_tokens || 0,
    generatedImages: safe.images?.generated_count || 0,
    failureRate: `${((safe.failure_rate || 0) * 100).toFixed(1)}%`,
    medianLatency: safe.median_latency_ms || 0,
    localEstimate: safe.missing_pricing_count > 0 ? '价格未核验' : formatUsd(safe.estimated_cost?.total),
    estimateIsInvoice: Boolean(safe.estimated_cost?.is_invoice_total),
    officialCost: Number.isFinite(Number(reconciliation?.official_cost_usd)) ? formatUsd(reconciliation.official_cost_usd) : '未对账',
    reconciliationStatus: reconciliation?.status || 'unavailable',
    groups: Array.isArray(safe.groups) ? safe.groups.map((row) => safe.missing_pricing_count > 0 ? { ...row, estimated_cost: null } : row) : [],
  };
}
