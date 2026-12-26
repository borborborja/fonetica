const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { formatBytes, createReadinessController } = require('./app-state.js');

const tick = () => new Promise((resolve) => setImmediate(resolve));
const flush = async () => {
  await tick();
  await tick();
};
function deferred() {
  let resolve, reject;
  const promise = new Promise((a, b) => {
    resolve = a;
    reject = b;
  });
  return { promise, resolve, reject };
}
function clock() {
  let id = 0;
  const tasks = new Map();
  return {
    tasks,
    schedule(fn, ms) {
      tasks.set(++id, { fn, ms });
      return id;
    },
    cancel(key) {
      tasks.delete(key);
    },
    runNext() {
      const first = tasks.entries().next().value;
      assert.ok(first, 'Expected an automatic retry');
      tasks.delete(first[0]);
      first[1].fn();
    },
  };
}

function application({
  status = () => ({ ready: true, storage_mode: 'local', whisper_provider: 'local' }),
  history = () => [],
} = {}) {
  const nodes = new Map(),
    events = new Map(),
    calls = [],
    timers = clock();
  class Element {
    constructor() {
      this.hidden = false;
      this.disabled = false;
      this.textContent = '';
      this.value = 'ca';
      this.paused = true;
      this.listeners = new Map();
      this.children = [];
      this.classList = { add() {}, remove() {}, toggle() {} };
    }
    get disabled() {
      return this._disabled;
    }
    set disabled(value) {
      this._disabled = Boolean(value);
    }
    addEventListener(name, handler) {
      this.listeners.set(name, handler);
    }
    append(...children) {
      this.children.push(...children);
    }
    replaceChildren(...children) {
      this.children = children;
    }
    removeAttribute(name) {
      delete this[name];
    }
    setAttribute(name, value) {
      this[name] = value;
    }
    getAttribute(name) {
      return this[name] ?? null;
    }
    pause() {
      this.paused = true;
      this.listeners.get('pause')?.();
    }
    showModal() {
      this.open = true;
    }
    close() {
      this.open = false;
    }
  }
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  const context = {
    console,
    Map,
    Promise,
    Number,
    Math,
    Date,
    Error,
    Blob,
    URL,
    localStorage: {
      getItem() {
        return null;
      },
      setItem() {},
      removeItem() {},
    },
    location: { assign() {} },
    setTimeout: timers.schedule,
    clearTimeout: timers.cancel,
    document: {
      getElementById: node,
      querySelectorAll: () => [],
      querySelector: () => new Element(),
      createElement: () => new Element(),
      body: new Element(),
    },
    addEventListener(name, handler) {
      events.set(name, handler);
    },
    AppPlayer: { pause() {}, setSource() {}, setRecord() {}, seek() {}, toggle() {} },
    ReadingView: { save: async () => {}, open() {}, refresh() {}, setActive() {} },
    SensitivityView: { save: async () => {}, open() {}, ready: () => false },
    WaveEditor: {
      load() {},
      range: () => ({ start: 0, end: 12 }),
      clock: (value) => String(value),
      position() {},
    },
  };
  context.fetch = async (uri) => {
    calls.push(uri);
    const data = await (uri === '/api/status'
      ? status()
      : uri === '/api/jobs'
        ? history()
        : Promise.reject(new Error('Unexpected request: ' + uri)));
    return { ok: true, status: 200, json: async () => data };
  };
  context.window = context;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'app-state.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'app.js'), 'utf8'), context);
  return {
    node,
    context,
    timers,
    calls,
    events,
    run: (code) => vm.runInContext(code, context),
    source() {
      vm.runInContext(
        "setSource({id:'sample',name:'sample.opus',bytes:34000,duration:12,audio_url:'/synthetic-audio'})",
        context
      );
    },
  };
}

test('small Opus uploads have a nonzero kB label instead of rounded zero MB', () => {
  assert.equal(formatBytes(34000), '34 kB');
  assert.equal(formatBytes(12000), '12 kB');
  assert.equal(formatBytes(500), '500 B');
  assert.equal(formatBytes(1_250_000), '1,3 MB');
  assert.equal(formatBytes(0), '0 B');
});

test('unknown or invalid sizes do not pretend to be empty files', () => {
  for (const value of [undefined, null, NaN, -1, Infinity])
    assert.equal(formatBytes(value), 'Mida no disponible');
});

test('readiness retries a failed network request and stops retrying once ready', async () => {
  const timers = clock(),
    states = [];
  let attempts = 0;
  const service = createReadinessController({
    fetchStatus: async () => {
      if (++attempts === 1) throw new Error('network offline');
      return { ready: true };
    },
    onState: (state) => states.push(state),
    schedule: timers.schedule,
    cancel: timers.cancel,
  });
  await service.refresh();
  assert.equal(service.current().ready, false);
  assert.match(service.current().reason, /connexió/);
  timers.runNext();
  await flush();
  assert.equal(service.current().ready, true);
  assert.equal(attempts, 2);
  assert.equal(timers.tasks.size, 0);
  assert.equal(states.at(-1).checking, false);
  service.dispose();
});

test('concurrent status checks share one request and dispose cancels retry', async () => {
  const timers = clock(),
    pending = deferred();
  let attempts = 0;
  const service = createReadinessController({
    fetchStatus: () => {
      attempts++;
      return pending.promise;
    },
    onState() {},
    schedule: timers.schedule,
    cancel: timers.cancel,
  });
  const a = service.refresh(),
    b = service.refresh();
  assert.equal(a, b);
  pending.resolve({ ready: false, ready_reason: 'Falta el model local.' });
  await a;
  assert.equal(attempts, 1);
  assert.equal(service.current().reason, 'Falta el model local.');
  assert.equal(timers.tasks.size, 1);
  service.dispose();
  assert.equal(timers.tasks.size, 0);
});

test('a failed history request does not disable a ready processing service', async () => {
  const app = application({
    history: async () => {
      throw new Error('history unavailable');
    },
  });
  await flush();
  app.source();
  assert.equal(app.node('process').disabled, false);
  assert.equal(app.node('service-state').hidden, true);
  assert.equal(app.node('history-message').hidden, false);
  assert.equal(app.node('source-detail').textContent, '34 kB · enregistrament local');
  assert.equal(app.node('process-hint').textContent, '12 seleccionats');
});

test('a hanging history request does not block readiness or overwrite a new upload', async () => {
  const pending = deferred(),
    app = application({ history: () => pending.promise });
  await flush();
  app.source();
  assert.equal(app.node('process').disabled, false);
  pending.resolve([
    { id: 'previous', status: 'completed', name: 'previous.wav', created_at: '2026-01-01T00:00:00Z' },
  ]);
  await flush();
  assert.equal(app.run('currentSource.id'), 'sample');
  assert.equal(app.calls.includes('/api/jobs/previous'), false);
});

test('missing model reason survives an upload and changing its selected interval', async () => {
  const app = application({
    status: () => ({ ready: false, ready_reason: 'Falta PhoneticXeus al servidor.' }),
  });
  await flush();
  app.source();
  await flush();
  app.context.WaveEditor.onRangeChange({ start: 1, end: 4, duration: 3 });
  assert.equal(app.node('process').disabled, true);
  assert.equal(app.node('service-state').hidden, false);
  assert.equal(app.node('service-state-message').textContent, 'Falta PhoneticXeus al servidor.');
  assert.equal(app.node('process-hint').textContent, 'Falta PhoneticXeus al servidor.');
});

test('the same uploaded audio becomes processable after an automatic readiness recovery', async () => {
  let available = false;
  const app = application({ status: () => ({ ready: available, ready_reason: 'Falta Whisper local.' }) });
  await flush();
  app.source();
  await flush();
  assert.equal(app.node('process').disabled, true);
  available = true;
  app.timers.runNext();
  await flush();
  assert.equal(app.node('process').disabled, false);
  assert.equal(app.run('currentSource.id'), 'sample');
  assert.equal(app.node('service-state').hidden, true);
});

test('manual recheck recovers from a startup network error without reuploading', async () => {
  let online = false;
  const app = application({
    status: () => {
      if (!online) throw new Error('connection refused');
      return { ready: true };
    },
  });
  await flush();
  app.source();
  await flush();
  assert.equal(app.node('process').disabled, true);
  online = true;
  await app.node('retry-service').listeners.get('click')();
  await flush();
  assert.equal(app.node('process').disabled, false);
  assert.equal(app.run('currentSource.id'), 'sample');
});

const { progress, flagged, subtitles, searchKey, profileBounds } = require('./app-state.js');

test('progress counts completed work only, and reserves completion for the final commit', () => {
  const workers = { phoneticxeus: { phase: 'inference', current: 1, completed: 0, total: 1 } };
  assert.equal(progress({ workers }).percent, 0);
  assert.equal(progress({ workers }).tracks[0].label, 'Bloc 1 de 1');
  workers.phoneticxeus = { phase: 'done', completed: 1, total: 1, preview: 'ɔ' };
  assert.equal(progress({ workers }).percent, 45);
  assert.equal(progress({ workers }).tracks[0].preview, 'ɔ');
  workers.whisper = { phase: 'done', completed: 1, total: 1 };
  assert.equal(progress({ workers }).percent, 90);
  assert.equal(progress({ workers, phase: 'reading' }).percent, 95);
  assert.equal(progress({ workers, status: 'completed' }).percent, 100);
});

test('overlapping or pre-roll anchors produce monotone SRT times in the original file', () => {
  const items = [
    { start: -0.01, end: 1.55, caption: ' Una  frase. ' },
    { start: 1.25, end: 2.5, caption: 'Una altra.\nI més.' },
    { start: 2.45, end: 3.05, caption: ' ' },
    { start: 3.15, end: 7, caption: 'Fi.' },
  ];
  assert.equal(
    subtitles(items, (item) => item.caption, 3599.125, 4),
    [
      '1',
      '00:59:59,125 --> 01:00:00,375',
      'Una frase.',
      '',
      '2',
      '01:00:00,375 --> 01:00:01,575',
      'Una altra. I més.',
      '',
      '3',
      '01:00:02,275 --> 01:00:03,125',
      'Fi.',
      '',
    ].join('\r\n')
  );
});

test('profile boundaries preserve the original sequence across overlapping word times', () => {
  const events = [0.05, 0.17, 0.22, 0.93].map((anchor_seconds) => ({ anchor_seconds }));
  const phrases = [
    { start: 0, end: 0.94, words: [{ last_token: 1 }, { last_token: null }] },
    { start: 0.05, end: 0.06, words: [{ last_token: null }] },
    { start: 0.07, end: 1, words: [{ last_token: 3 }] },
  ];
  profileBounds(phrases, events);
  const groups = phrases.map(({ bounds }) =>
    events.filter((e) => e.anchor_seconds >= bounds.left && e.anchor_seconds < bounds.right)
  );
  assert.deepEqual(
    groups.map((g) => g.length),
    [2, 0, 2]
  );
  assert.deepEqual(groups.flat(), events);
  profileBounds(phrases, null);
  assert(phrases.every((s) => s.bounds.right >= s.bounds.left));
});

test('a diacritic in either Unicode representation matches, without conflating different sounds', () => {
  assert.equal(searchKey('  FONE\u0300TICA '), searchKey('Fonètica'));
  assert.notEqual(searchKey('e'), searchKey('ɛ'));
  assert.notEqual(searchKey('n'), searchKey('n̪'));
});

test('zero loss stays unmarked and the threshold uses exact thousandths', () => {
  assert.equal(flagged(0, 100), false);
  assert.equal(flagged(0.399, 60), false);
  assert.equal(flagged(0.4, 60), true);
  assert.equal(flagged(0.001, 100), true);
});

test('an old in-flight response cannot overwrite a second selection of the same job', async () => {
  const app = application(),
    data = deferred();
  await flush();
  app.context.fetch = async () => ({ ok: true, status: 200, json: () => data.promise });
  app.run("selectedId='task';currentRecord={id:'task',status:'running'};poll('task',0)");
  app.timers.runNext();
  await flush();
  app.run("stopPolling();currentRecord={id:'task',status:'completed'}");
  data.resolve({ id: 'task', status: 'running', stage: 'stale' });
  await flush();
  assert.equal(app.run('currentRecord.status'), 'completed');
  assert.equal(app.timers.tasks.size, 0);
});
