import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

const project = fileURLToPath(new URL('..', import.meta.url));
const root = process.env.ARK_SKILL_TEST_ROOT || resolve(project, 'skills/ark');
const suffix = process.env.ARK_SKILL_TEST_ROOT ? '' : '-ark';
const python = process.env.ARK_SKILL_TEST_PYTHON || resolve(project, 'backend/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');

// These historical executable paths must fail closed even when invoked directly.
// --help is safe for the upstream baseline: it exits before any provider call.
for (const [skill, file, runtime] of [
  ['xinghe-crossborder-detail-3', 'generate_image.py', python],
  ['xinghe-crossborder-detail-3', 'generate_batch.py', python],
  ['xinghe-reference-image-remix-3', 'xinghe-image-fallback.mjs', process.execPath],
]) {
  test(`legacy image entrypoint cannot bypass project approval: ${file}`, () => {
    const script = resolve(root, skill + suffix, 'scripts', file);
    const result = spawnSync(runtime, [script, '--help'], { encoding: 'utf8', timeout: 10000, windowsHide: true });
    assert.equal(result.error, undefined);
    assert.equal(result.status, 78, result.stderr || result.stdout);
    assert.match(result.stderr, /project_image_approval_required/);
    assert.equal(result.stdout, '');
  });
}
