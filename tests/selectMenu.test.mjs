import test from 'node:test';
import assert from 'node:assert/strict';

import { nextMenuIndex } from '../src/utils/selectMenu.js';

test('自定义下拉菜单支持方向键循环选择', () => {
  assert.equal(nextMenuIndex(0, 'ArrowDown', 4), 1);
  assert.equal(nextMenuIndex(3, 'ArrowDown', 4), 0);
  assert.equal(nextMenuIndex(0, 'ArrowUp', 4), 3);
  assert.equal(nextMenuIndex(2, 'Home', 4), 0);
  assert.equal(nextMenuIndex(1, 'End', 4), 3);
});

test('无可选项或无关按键不会产生错误索引', () => {
  assert.equal(nextMenuIndex(2, 'Enter', 4), 2);
  assert.equal(nextMenuIndex(0, 'ArrowDown', 0), -1);
});
