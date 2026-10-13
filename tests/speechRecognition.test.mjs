import test from 'node:test';
import assert from 'node:assert/strict';

import { appendTranscript, createSpeechRecognitionSession } from '../src/utils/speechRecognition.js';

function fakeSpeech() {
 let instance;
 let stopped=0;
 const env={SpeechRecognition:class {
  constructor(){instance=this;}
  start(){}
  stop(){this.onerror?.({error:'aborted'});this.onend?.();}
 },navigator:{mediaDevices:{getUserMedia:async()=>({getTracks:()=>[{stop(){stopped++;}}]})}},AudioContext:class {
  createAnalyser(){return {};}
  createMediaStreamSource(){return {connect(){}};}
  close(){return Promise.resolve();}
 }};
 return {env,get instance(){return instance;},get stopped(){return stopped;}};
}

for(const [code,expected] of [['network',/浏览器.*语音.*服务/],['not-allowed',/权限/],['no-speech',/没有检测到/],['audio-capture',/麦克风/],['service-not-allowed',/浏览器/]]) {
 test(`语音错误 ${code} 给出对应原因而非统一中断提示`,async()=>{
  const fake=fakeSpeech(),errors=[];
  const session=createSpeechRecognitionSession({env:fake.env,onError:e=>errors.push(e)});
  await session.start();fake.instance.onerror({error:code});
  assert.match(errors[0].message,expected);
  await session.stop();assert.equal(fake.stopped,1);
 });
}
test('主动停止时不把 aborted 报为识别失败',async()=>{
 const fake=fakeSpeech(),errors=[];
 const session=createSpeechRecognitionSession({env:fake.env,onError:e=>errors.push(e)});
 await session.start();await session.stop();assert.deepEqual(errors,[]);
});
test('等待麦克风授权时取消不会在稍后重新开启录音',async()=>{
 const fake=fakeSpeech();let grant,stopped=false;
 fake.env.navigator.mediaDevices.getUserMedia=()=>new Promise(resolve=>{grant=resolve;});
 const session=createSpeechRecognitionSession({env:fake.env});
 const starting=session.start();await session.stop();grant({getTracks:()=>[{stop(){stopped=true;}}]});
 assert.equal(await starting,false);assert.equal(stopped,true);assert.equal(fake.instance,undefined);
});

test('语音文本追加时保留已有输入并补一个空格', () => {
  assert.equal(appendTranscript('比较三家供应商', '并生成采购建议'), '比较三家供应商 并生成采购建议');
  assert.equal(appendTranscript('', '生成采购建议'), '生成采购建议');
});

test('语音会话输出临时与最终文本，并在停止时释放麦克风', async () => {
  const listeningStates = [];
  const interimTexts = [];
  const finalTexts = [];
  let recognitionInstance;
  let connectedAnalyser;
  let trackStopped = false;
  let contextClosed = false;

  class FakeRecognition {
    constructor() {
      recognitionInstance = this;
    }
    start() { this.started = true; }
    stop() { this.stopped = true; this.onend?.(); }
  }

  const analyser = { fftSize: 0, smoothingTimeConstant: 0 };
  const env = {
    SpeechRecognition: FakeRecognition,
    navigator: {
      mediaDevices: {
        getUserMedia: async () => ({ getTracks: () => [{ stop: () => { trackStopped = true; } }] }),
      },
    },
    AudioContext: class {
      createAnalyser() { return analyser; }
      createMediaStreamSource() {
        return { connect: (value) => { connectedAnalyser = value; } };
      }
      close() { contextClosed = true; return Promise.resolve(); }
    },
  };

  const session = createSpeechRecognitionSession({
    env,
    onListeningChange: (value) => listeningStates.push(value),
    onInterimTranscript: (value) => interimTexts.push(value),
    onFinalTranscript: (value) => finalTexts.push(value),
  });

  assert.equal(session.supported, true);
  assert.equal(await session.start(), true);
  assert.equal(recognitionInstance.lang, 'zh-CN');
  assert.equal(recognitionInstance.continuous, true);
  assert.equal(recognitionInstance.interimResults, true);
  assert.equal(connectedAnalyser, analyser);
  assert.equal(session.getAnalyser(), analyser);

  recognitionInstance.onresult({
    resultIndex: 0,
    results: [
      { 0: { transcript: '正在比较' }, isFinal: false },
      { 0: { transcript: '确认采购建议' }, isFinal: true },
    ],
  });

  assert.deepEqual(interimTexts, ['正在比较', '']);
  assert.deepEqual(finalTexts, ['确认采购建议']);

  await session.stop();
  assert.equal(trackStopped, true);
  assert.equal(contextClosed, true);
  assert.deepEqual(listeningStates, [true, false]);
});

test('浏览器不支持语音识别时返回明确错误', async () => {
  const errors = [];
  const session = createSpeechRecognitionSession({
    env: { navigator: {} },
    onError: (error) => errors.push(error),
  });

  assert.equal(session.supported, false);
  assert.equal(await session.start(), false);
  assert.equal(errors[0].code, 'unsupported');
});
