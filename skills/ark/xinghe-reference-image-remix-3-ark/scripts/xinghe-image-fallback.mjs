#!/usr/bin/env node
// Legacy standalone provider fallback is disabled in the project Ark copy.
console.error("project_image_approval_required: Use the project Agent conversation and human approval. See references/ark-project-entry.md; this script sends no requests.");
process.exitCode = 78;
