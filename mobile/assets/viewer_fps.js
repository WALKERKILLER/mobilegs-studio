// The standalone viewer exposes its PlayCanvas app after the first frame.
// Injecting here also works for scenes already downloaded to the phone.
(() => {
  window.mgsStopFps?.();
  const app = window.app;
  if (!app?.on || !app.off) return;

  let frames = [];
  let timer = setInterval(sample, 500);
  let previous;
  function report(fps) {
    if (fps !== previous) window.FrameRate.postMessage(String(fps));
    previous = fps;
  }

  function idle() {
    clearInterval(timer);
    timer = undefined;
    frames = [];
    report(0);
  }

  function sample() {
    const now = performance.now();
    frames = frames.filter(t => now - t <= 1000);
    const last = frames[frames.length - 1];
    if (!frames.length || now - last >= 500) return idle();
    if (last > frames[0]) {
      report(Math.round(1000 * (frames.length - 1) / (last - frames[0])));
    }
  }

  // frameend also fires on ticks where the on-demand renderer skipped drawing.
  function rendered() {
    if (document.hidden) return;
    frames.push(performance.now());
    timer ??= setInterval(sample, 500);
  }

  app.on('postrender', rendered);
  document.addEventListener('visibilitychange', idle);
  window.mgsStopFps = () => {
    clearInterval(timer);
    app.off('postrender', rendered);
    document.removeEventListener('visibilitychange', idle);
    delete window.mgsStopFps;
  };
})();
