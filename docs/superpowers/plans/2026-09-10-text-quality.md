# Long image text quality implementation plan

Goal: implement the user-approved locked-copy, independent OCR, bounded correction and recheck pipeline. Preserve one complete long canvas.

Architecture: typed normalized text regions store exact copy separately from prompts. Local RapidOCR checks rendered pixels without receiving expected text. Deterministic font rendering is the user-authorized fallback; no extra paid retries. Persist original and corrected files separately, plus before/after observations. Packaging remains explicitly unverified unless separately reviewed.

Files: services/text_quality.py (contract, OCR, checks, correction), api/image_text.py (owned persisted review), image_service.py (automatic post-generation hook), templates.py (contract preparation), main.py (route), tests/test_text_quality.py, verification/detail-pages (real sample evidence).

Steps:
- Write failing tests for incorrect copy, low confidence, invalid regions, unchanged outside pixels, missing OCR and bounded correction.
- Implement local OCR adapter and validated contracts. No fuzzy-match passing or guessing product facts.
- Add idempotent owned API and automatic hook when a frozen contract exists. Preserve original file and annotate quality separately from generation success.
- Validate on existing sample without new paid model calls, inspect visual result, document shortcomings.

Constraints: no secrets exposed; no implicit paid retries; no claim OCR guarantees typography; no claim product-label correctness from marketing-copy checks. Current chat legacy composition is not replaced by this quality module.
