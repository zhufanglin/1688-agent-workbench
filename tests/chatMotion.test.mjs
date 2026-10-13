import test from 'node:test';
import assert from 'node:assert/strict';
import * as motion from '../src/utils/chatMotion.js';
test('follow only near bottom and clamp overscroll',()=>{
 assert.equal(motion.isNearBottom({scrollHeight:2000,clientHeight:800,scrollTop:1190}),true);
 assert.equal(motion.isNearBottom({scrollHeight:2000,clientHeight:800,scrollTop:300}),false);
 assert.equal(motion.isNearBottom({scrollHeight:2000,clientHeight:800,scrollTop:1300}),true);
});
