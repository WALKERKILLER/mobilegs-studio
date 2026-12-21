const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { readFileSync } = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');

const script = readFileSync(require.resolve('../assets/viewer_fps.js'), 'utf8');

test('reports drawn frames, goes idle and resumes without counting the pause', t => {
  t.mock.timers.enable({ apis: ['Date', 'setInterval'] });
  const samples = [];
  const app = new EventEmitter();
  const window = { app, FrameRate: { postMessage: value => samples.push(value) } };
  const context = {
    window, document: new EventTarget(), performance: { now: Date.now },
    setInterval, clearInterval,
  };
  const draw = (count, ms) => {
    for (let i = 0; i < count; ++i) {
      app.emit('postrender');
      t.mock.timers.tick(ms);
    }
  };

  vm.runInNewContext(script, context);
  t.mock.timers.tick(500);
  assert.deepEqual(samples, ['0']);
  draw(25, 20);
  draw(10, 50);
  assert.deepEqual(samples, ['0', '50', '36']);
  for (let i = 0; i < 50; i++) {
    app.emit('frameend');
    t.mock.timers.tick(20);
  }
  assert.equal(samples.at(-1), '0');
  draw(10, 50);
  assert.equal(samples.at(-1), '20');

  window.mgsStopFps();
  samples.length = 0;
  draw(50, 20);
  t.mock.timers.tick(1000);
  assert.deepEqual(samples, []);
});
