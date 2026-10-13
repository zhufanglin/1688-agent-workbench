import test from 'node:test';
import assert from 'node:assert/strict';
import {initialDraft, pickUsableModel, useExample} from '../src/state.js';

// 服务器上真实的模型清单（2026-09-16 实测）：gpt-image-2.5 那把钥匙没有，
// ARK 的三把 seedream 是好的 —— 用户就是在这份清单上撞到「gpt-image-2.5 未配置」。
const SERVER = [
  {id: 'image25', label: 'gpt-image-2.5', ready: false},
  {id: 'seedream-5-lite', label: 'Seedream 5.0 Lite', ready: true},
  {id: 'seedream-4-5', label: 'Seedream 4.5', ready: true},
  {id: 'seedream-4-0', label: 'Seedream 4.0', ready: true},
];
// 本机那份：四把钥匙都有 —— 这种情况**不该换**（否则等于把用户的选择改掉）。
const LOCAL = SERVER.map((m) => ({...m, ready: true}));

test('默认模型不可用时，换成第一个可用的', () => {
  // 草稿写死 image25（gpt-image-2.5），而它没钥匙 → 界面一打开就指着"未配置"。
  assert.equal(initialDraft().model_id, 'image25');
  assert.deepEqual(pickUsableModel(initialDraft(), SERVER), {model_id: 'seedream-5-lite'});
});

test('默认模型可用时一个字都不动', () => {
  assert.deepEqual(pickUsableModel(initialDraft(), LOCAL), {});
  // 用户自己选过的模型也一样：可用就别动
  assert.deepEqual(pickUsableModel({...initialDraft(), model_id: 'seedream-4-0'}, SERVER), {});
});

test('全都不可用时不乱换 —— 保持原样，让界面继续显示"未配置"', () => {
  const none = SERVER.map((m) => ({...m, ready: false}));
  assert.deepEqual(pickUsableModel(initialDraft(), none), {});
});

test('清单还没读回来（空/未定义）时不动、不报错', () => {
  assert.deepEqual(pickUsableModel(initialDraft(), []), {});
  assert.deepEqual(pickUsableModel(initialDraft(), undefined), {});
});

test('点示例不会掉回不可用的模型', () => {
  const example = {template_id: 'infographic', skill_id: 'main-image', asset_type: 'feature',
                   brief: '做一张卖点信息图', size: '1024x1024', copy_mode: 'auto'};
  // 示例里没有 model_id（目录里的示例给的是 model 标签，不是 id）→
  // 以前会硬回落到 image25（不可用），现在沿用当前已选。
  const draft = {...initialDraft(), model_id: 'seedream-5-lite'};
  assert.equal(useExample(draft, example).model_id, 'seedream-5-lite');
  // 示例确实指定了 model_id 时要听示例的
  assert.equal(useExample(draft, {...example, model_id: 'seedream-4-0'}).model_id, 'seedream-4-0');
});
