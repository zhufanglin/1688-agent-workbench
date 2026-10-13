# Family recommendation review

Reviewed scope: `src/data/memoryRecommendations.js`, `src/components/agent/MemoryPicker.jsx`, `src/components/agent/memory-recommendations.css`, and the `draft={draft}` integration in `AgentWorkbench.jsx`. Other pre-existing changes in the dirty checkout are outside this review.

## Spec verdict

Pass by code inspection. Recommendations are computed locally from confirmed, unexpired family memories. Name normalization and removal of a trailing `系列` support the requested deterministic matching; every eligible match is returned. Typing does not invoke selection or a model API. Explicit selection uses the existing selection callback and `{id, version}` submission path. Shop selections are preserved when choosing or clearing a family. SKU-scoped records are excluded. Fuzzy or semantic matching is outside the agreed scope.

## Quality verdict

No important or critical findings in the scoped change. Loading and failed refreshes suppress recommendation actions; request-generation checks prevent older responses from replacing newer results. Existing manual shop/family selectors remain available, with disabled-state protection. A changed or unavailable selection is called out and can be cleared before selecting again. Layout is bounded by a scrollable container and permits long text wrapping.

Validation limits: inspected both new test files without rerunning them, as requested. The coordinator reported two passing unit tests; browser execution and the production build were still in progress during this review. Therefore this verdict is a source review, not an independent assertion that browser checks or the build passed.
