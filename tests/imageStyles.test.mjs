import test from 'node:test';
import assert from 'node:assert/strict';
import {imageStyles,styleMessage} from '../src/data/imageStyles.js';
test('image style selection sends explicit generation intent and supported dimensions',()=>{
 assert.equal(imageStyles.length,3);
 assert.equal(styleMessage('你好',''),'你好');
 assert.match(styleMessage('清爽一点','detail'),/生成一张完整电商详情长图，尺寸 1440x3120/);
 assert.match(styleMessage('自然光','scene'),/生活场景商品图，尺寸 1024x1024/);
 assert.match(styleMessage('白底','main'),/商品主图，尺寸 1024x1024/);
});
