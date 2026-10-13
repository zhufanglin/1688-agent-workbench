# Natural memory scoped review

Reviewed 2026-09-08: `natural_memory.py`, the natural extraction branch in `memory_candidates.py`, the callback and response branch in `agent.py`, and `test_natural_memory.py`. Existing gateway, memory validation, and test fixtures were read for context. Unrelated dirty-tree changes were outside scope. No production calls, code edits, or whole-suite tests were made by this reviewer.

## Strengths

- One fast-mode gateway invocation reuses budget and usage tracking. Extraction failures fall back without a second invocation.
- The current message is the model input. Structured labels retain their deterministic path.
- Returned scope and fields pass the existing whitelist and secret validation; model output cannot set confirmation state or overwrite an existing memory.
- Network work precedes the serialized insertion transaction. New cards remain pending and use the existing human confirmation workflow.

## Important findings

1. **P2: Generality words in unrelated clauses allow SKU facts into family memory** — `backend/app/services/natural_memory.py:49`.

   The guard only checks that the evidence contains the subject, `系列`, a generality token, and the value. Whole-message evidence therefore passes for `请记住，晨曦系列都喜欢白底简洁。这款使用316不锈钢。` when the returned family material is `316不锈钢`. The generality statement concerns the visual style; the material belongs only to this SKU. A direct invocation with an in-memory fake gateway reproduced an accepted family payload. This violates the explicit scope constraint even though subsequent human confirmation remains required. Validate that the generality assertion applies to the extracted attribute in its own clause, and reject ambiguous/cross-clause or negated generality evidence. Add a fake regression with the entire message as evidence.

2. **P2: Ordinary natural-language colon punctuation prevents extraction** — `backend/app/services/memory_candidates.py:88`.

   The eligibility check excludes any line matching `LABEL_RE`, including unknown labels. `请记住：晨曦保温杯系列都使用316不锈钢` matches that regex with `请记住` as its label, but `_labelled` recognizes neither a scope nor an attribute. Consequently the new feature does not invoke the extractor and asks the user for structured labels for a clear natural-language request. Limit this exclusion to recognized structured labels, and test the colon-prefixed natural request while preserving the known-label zero-call path.

## Assessment

Initial verdict: ready with fixes to the two findings above. The implementation otherwise stays within the authorized pending-card workflow. The reviewer did not run the parent's ongoing regression suite or assess its result; the runtime reproduction used only a local fake and did not access an external model.

## Scoped follow-up review

The two original reproductions are addressed: family fact evidence now rejects cross-punctuation evidence and explicit SKU references; colon detection now only excludes recognized structured labels. The associated fake regressions exercise both cases. Removing the 20-character minimum and measuring the description after the explicit remember command also enables the supplied short, substantive request while leaving the bare command outside extraction eligibility.

One important residual issue remains in the modified family validation: the enumerated negation blacklist misses common predicates such as `不采用` and `不含`. With `请记住晨曦系列都不采用塑料`, an output containing family material `塑料` and evidence `晨曦系列都不采用塑料` still passes, converting an explicit exclusion into a positive memory. Extend negation handling or conservatively require an affirmative attribute assertion; preserve valid material names such as `不锈钢`. Add a fake regression for this case. Original P2 findings are closed for their concrete reproductions; the current recommendation remains **with fixes** for this residual factual inversion. These local evidence checks remain heuristics and do not prove arbitrary natural-language entailment.

## Final scoped verification

The residual factual-inversion finding is now closed. `natural_memory.py:55` rejects `不采用` and `不含` through a conservative negative-expression check, while exempting the common positive terms `不锈` and `不粘`. `test_negative_material_statement_cannot_be_inverted_to_positive_fact` supplies the exact reported false output through the API fake and asserts that no candidate or stored memory is produced. This reviewer inspected the final change and regression; the parent is running the related 22-test suite, so its outcome is not asserted here.

**Final review verdict: ready within the reviewed scope, subject to the parent's running checks passing.** All concrete important findings from this review have been addressed. Conservative rejection of some legitimate terminology is an accepted fallback-to-manual tradeoff for this version. Human review remains required for the complete meaning of extracted text; the local validation is not a general natural-language proof system. No model/provider calls were made during any review pass.
