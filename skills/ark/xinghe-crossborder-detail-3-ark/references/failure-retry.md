# Failure Retry Rules

Use these rules to report problems and prepare a user-requested revision. Read ark-project-entry.md before any execution; these quality notes do not authorize a retry.

## Report Before Regeneration

Stop and report the affected module when:

- API returns transient error.
- Image ratio does not match the requested ratio or platform size.
- Product is badly distorted.
- Text is garbled.
- A fake logo, fake certification, rating, review, or unsupported claim appears.
- Model identity changes significantly.

For timeouts, disconnects, transient errors or missing outputs, first inspect the project's task and billing records; an absent local file does not mean the request was not charged. Do not retry automatically. A revised prompt, changed size or regeneration requires a new approved project step, and unsupported sizes remain blocked.

## Shorten Prompt on Retry

Keep:

- Campaign Style Lock
- Model Identity Lock if needed
- Product reference sentence
- Module task
- Headline and labels
- Avoid list

Remove:

- Long descriptive prose
- Too many scene props
- Extra body copy
- Multiple competing visual metaphors

## Safer Regeneration Patterns

- Text failure: use fewer labels; replace paragraphs with icons.
- Product drift: make product larger, front-facing, and explicitly preserve visible structure.
- Model drift: crop below eyes, use side/back view, ghost mannequin, or product-only detail.
- Fake brand prop: specify “generic unbranded props only”.
- Unsupported claim: replace with “visible package claim” or remove the claim.
- Wrong size: retain the exact target canvas and report the mismatch. Do not retry with a prompt-only ratio fix; first verify the project can send that size and obtain the required approval.
