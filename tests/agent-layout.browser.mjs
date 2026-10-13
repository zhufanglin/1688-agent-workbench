import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({channel: 'msedge', headless: true});
try {
  for (const width of [1280, 390]) {
    const page = await browser.newPage({viewport: {width, height: 800}});
    await page.setContent(`<style>${readFileSync(new URL('../src/styles.css', import.meta.url), 'utf8')}</style>
      <div class="agent-chat-page" style="height:700px"><div class="agent-workbench"><div class="agent-workbench-body agent-history-collapsed"><div class="agent-workbench-main">
      <div class="agent-conversation-scroll"><div class="agent-timeline">${Array.from({length: 12}, () => '<article class="agent-message"><div style="height:100px">历史消息</div></article>').join('')}<button id="approval">人工批准</button></div>
      <section id="board" style="height:400px">素材看板</section></div><div class="agent-composer"><textarea rows="3">输入</textarea></div>
      </div></div></div></div>`);
    const bounds = await page.evaluate(() => {
      const timeline = document.querySelector('.agent-timeline');
      const board = document.querySelector('#board');
      const last = document.querySelector('#approval');
      const composer = document.querySelector('.agent-composer');
      return {lastBottom: last.getBoundingClientRect().bottom, timelineBottom: timeline.getBoundingClientRect().bottom,
        boardTop: board.getBoundingClientRect().top, composerBottom: composer.getBoundingClientRect().bottom};
    });
    assert.ok(bounds.lastBottom <= bounds.timelineBottom + 1, `${width}: messages overflow timeline`);
    assert.ok(bounds.timelineBottom <= bounds.boardTop + 1, `${width}: timeline overlaps board`);
    assert.ok(bounds.composerBottom <= 800, `${width}: composer outside viewport`);
    await page.locator('#approval').scrollIntoViewIfNeeded();
    const approval = await page.locator('#approval').boundingBox();
    const composer = await page.locator('.agent-composer').boundingBox();
    assert.ok(approval.y >= 0 && approval.y + approval.height <= composer.y + 1, `${width}: approval hidden by composer`);
    await page.close();
  }
  console.log('Desktop/mobile chat layout passed');
} finally { await browser.close(); }
