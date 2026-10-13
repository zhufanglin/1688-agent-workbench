import test from 'node:test';
import assert from 'node:assert/strict';

const focusTrap = await import('../src/utils/focusTrap.js').catch(() => null);

test('焦点循环工具存在', () => {
  assert.ok(focusTrap, '弹窗应提供可测试的焦点循环逻辑');
});

test('Tab 在末尾回到第一个，Shift+Tab 在开头回到最后一个', () => {
  const { getNextFocusIndex } = focusTrap;
  assert.equal(getNextFocusIndex(3, 4, false), 0);
  assert.equal(getNextFocusIndex(0, 4, true), 3);
});

test('焦点在弹窗内部按正常顺序移动', () => {
  const { getNextFocusIndex } = focusTrap;
  assert.equal(getNextFocusIndex(1, 4, false), 2);
  assert.equal(getNextFocusIndex(2, 4, true), 1);
  assert.equal(getNextFocusIndex(-1, 4, false), 0);
});
