import React, { useEffect, useRef } from 'react';

export function VoiceWaveform({ analyser }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const context = canvas.getContext('2d');
    const ratio = window.devicePixelRatio || 1;
    const width = 230;
    const height = 38;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    context.scale(ratio, ratio);
    const data = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
    let frame;

    const draw = () => {
      context.clearRect(0, 0, width, height);
      if (analyser && data) analyser.getByteFrequencyData(data);
      const bars = 31;
      const gap = width / (bars - 1);
      context.strokeStyle = 'rgba(194, 194, 194, .72)';
      context.lineWidth = 3;
      context.lineCap = 'round';
      for (let index = 0; index < bars; index += 1) {
        const dataIndex = data ? Math.floor((index / bars) * data.length * .58) : 0;
        const strength = data ? data[dataIndex] / 255 : 0;
        const centerIndex = (bars - 1) / 2;
        const centerLift = Math.max(0, 1 - Math.abs(index - centerIndex) / 5);
        const centerMarker = index === centerIndex ? 22 : 0;
        const barHeight = Math.max(2.5, Math.min(29, strength * 30 + centerLift * 3 + centerMarker));
        const x = index * gap;
        context.beginPath();
        context.moveTo(x, (height - barHeight) / 2);
        context.lineTo(x, (height + barHeight) / 2);
        context.stroke();
      }
      frame = window.requestAnimationFrame(draw);
    };
    draw();
    return () => window.cancelAnimationFrame(frame);
  }, [analyser]);

  return <canvas ref={canvasRef} className="agent-voice-waveform" role="img" aria-label="实时语音波形" />;
}
