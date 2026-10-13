export function appendTranscript(base = '', spoken = '') {
  const current = base.trim();
  const addition = spoken.trim();
  if (!current) return addition;
  if (!addition) return current;
  return `${current} ${addition}`;
}

function recognitionError(code, message) {
  return { code, message };
}

const speechErrors = {
  network: '无法连接浏览器的语音识别服务。当前不是火山方舟语音服务；请检查网络，或先使用文字输入。',
  'not-allowed': '麦克风权限未开启，请在浏览器的网站权限中允许使用麦克风。',
  'service-not-allowed': '当前浏览器不允许使用语音识别服务，请换用支持语音识别的浏览器，或使用文字输入。',
  'no-speech': '没有检测到说话声音，请检查麦克风后重新点击语音输入。',
  'audio-capture': '无法采集麦克风声音，请检查设备连接以及是否被其他程序占用。',
  aborted: '语音识别被浏览器取消，请重新点击语音输入。',
  'language-not-supported': '当前浏览器的语音服务不支持中文识别，请使用文字输入。',
};

export function createSpeechRecognitionSession({
  env = typeof window === 'undefined' ? {} : window,
  onListeningChange = () => {},
  onInterimTranscript = () => {},
  onFinalTranscript = () => {},
  onError = () => {},
} = {}) {
  const Recognition = env.SpeechRecognition || env.webkitSpeechRecognition;
  const AudioContext = env.AudioContext || env.webkitAudioContext;
  const mediaDevices = env.navigator?.mediaDevices;
  const supported = Boolean(Recognition && mediaDevices?.getUserMedia && AudioContext);
  let active = null;

  const finish = async (run) => {
    if (!run || run.finished) return;
    run.finished = true;
    for (const track of run.stream?.getTracks?.() || []) track.stop();
    if (active === run) {
      active = null;
      if (run.listening) {
        onListeningChange(false);
      }
    }
    try { await run.audioContext?.close?.(); } catch { /* Already closed by the browser. */ }
  };

  return {
    supported,
    getAnalyser: () => active?.analyser || null,
    start: async () => {
      if (!supported) {
        onError(recognitionError('unsupported', '当前浏览器不支持语音输入'));
        return false;
      }
      if (active) return Boolean(active.listening);
      const run = { listening: false, finished: false, stopping: false };
      active = run;
      try {
        const stream = await mediaDevices.getUserMedia({ audio: true });
        if (active !== run || run.finished) {
          for (const track of stream.getTracks()) track.stop();
          return false;
        }
        run.stream = stream;
        const audioContext = new AudioContext();
        run.audioContext = audioContext;
        const analyser = audioContext.createAnalyser();
        run.analyser = analyser;
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.78;
        audioContext.createMediaStreamSource(stream).connect(analyser);

        const recognition = new Recognition();
        run.recognition = recognition;
        recognition.lang = 'zh-CN';
        recognition.continuous = true;
        recognition.interimResults = true;
        recognition.maxAlternatives = 1;
        recognition.onresult = (event) => {
          if (active !== run || run.finished) return;
          let interim = '';
          let final = '';
          for (let index = event.resultIndex; index < event.results.length; index += 1) {
            const transcript = event.results[index]?.[0]?.transcript || '';
            if (event.results[index].isFinal) final += transcript;
            else interim += transcript;
          }
          if (interim.trim()) onInterimTranscript(interim.trim());
          if (final.trim()) {
            onFinalTranscript(final.trim());
            onInterimTranscript('');
          }
        };
        recognition.onerror = (event) => {
          if (active !== run || run.finished) return;
          const code = event.error || 'recognition-error';
          if (!(run.stopping && code === 'aborted')) {
            onError(recognitionError(code, speechErrors[code] || '浏览器语音识别失败，请重新尝试或使用文字输入。'));
          }
          void finish(run);
        };
        recognition.onend = () => { void finish(run); };
        recognition.start();
        if (run.finished) return false;
        run.listening = true;
        onListeningChange(true);
        return true;
      } catch (error) {
        if (active !== run || run.finished) return false;
        await finish(run);
        const denied = error?.name === 'NotAllowedError' || error?.name === 'SecurityError';
        onError(recognitionError(denied ? 'permission-denied' : 'microphone-error', denied ? '麦克风权限未开启' : '无法使用麦克风，请检查设备'));
        return false;
      }
    },
    stop: async () => {
      const run = active;
      if (!run) return;
      run.stopping = true;
      try { run.recognition?.stop(); } catch { /* Recognition may already have ended. */ }
      await finish(run);
    },
  };
}
