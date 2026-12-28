/** Exercise native Chromium tool discovery and execution against an isolated Fonètica CPU instance. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const base = new URL(process.argv[2] || 'http://127.0.0.1:18765/');
assert(['localhost', '127.0.0.1'].includes(base.hostname));

async function main() {
  const browser = await chromium.launch({ args: ['--enable-blink-features=WebMCP,WebMCPTesting'] });
  const page = await browser.newPage({ locale: 'ca-ES', viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(15000);
  const errors = [];
  let submissions = 0;
  page.on('pageerror', (e) => errors.push(String(e)));
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url() === new URL('/api/jobs', base).href) submissions++;
  });
  const el = (id) => page.locator('#' + id);
  const click = (id) => el(id).click();
  async function tools() {
    return page.evaluate(async () => (await document.modelContext.getTools()).map((t) => t.name).sort());
  }
  async function invoke(name, input = {}) {
    return page.evaluate(
      async ([name, input]) => {
        const ctx = document.modelContext;
        const tool = (await ctx.getTools()).find((t) => t.name === 'fonetica_' + name);
        if (!tool) throw new Error('Missing native WebMCP tool ' + name);
        const output = await ctx.executeTool(tool, input);
        return typeof output === 'string' ? JSON.parse(output) : output;
      },
      [name, input]
    );
  }
  const onlyStatus = ['fonetica_status'];
  async function allow() {
    await click('assistant-button');
    await el('assistant-allow').waitFor();
    await click('assistant-allow');
    await el('assistant-dialog').waitFor({ state: 'hidden' });
    await el('assistant-active').waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  }
  async function waitForJob() {
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      const status = await invoke('status');
      assert(!('text' in status) && !('ipa' in status));
      if (!['running', 'queued'].includes(status.status)) return status;
      assert(status.retry_after_seconds > 0);
      await new Promise((resolve) => setTimeout(resolve, status.retry_after_seconds * 1000));
    }
    throw new Error('Timeout waiting for the local models');
  }
  try {
    const info = await (await page.request.get(new URL('/api/status', base).href)).json();
    assert.equal(info.storage_mode, 'ephemeral');
    assert.equal(info.whisper_provider, 'local');
    if (process.argv[3] === 'disabled') {
      assert.equal(info.mcp_enabled, false);
      assert.equal(info.assistant_protocol, null);
      await page.goto(base.href);
      await el('use-sample').waitFor();
      assert.deepEqual(await tools(), []);
      assert(await el('assistant-button').isHidden());
      await click('use-sample');
      await click('process');
      await el('result-workspace').waitFor({ state: 'visible', timeout: 180000 });
      assert.deepEqual(await tools(), []);
      const jobs = await (await page.request.get(new URL('/api/jobs', base).href)).json();
      assert.equal(jobs.length, 1);
      const response = await page.request.get(new URL('/api/jobs/' + jobs[0].id + '/transcript', base).href);
      assert.equal(response.status(), 403);
      assert.deepEqual(errors, []);
      console.log(
        'MCP_ENABLED=0 OK · no tools, manual CPU transcription works and the transcript endpoint is disabled'
      );
      return;
    }
    assert.equal(info.assistant_protocol, 1);
    assert(info.ready);
    await page.goto(base.href);
    await el('use-sample').waitFor();
    assert(
      await page.evaluate(() => !!document.modelContext?.getTools),
      'WebMCP requires the pinned Chromium with WebMCP testing enabled'
    );
    await page.waitForFunction(async () =>
      (await document.modelContext.getTools()).some((tool) => tool.name === 'fonetica_status')
    );
    assert.deepEqual(await tools(), onlyStatus);
    const denied = await invoke('status');
    assert.equal(denied.access, 'not_granted');
    await click('assistant-button');
    assert(await el('assistant-allow').isHidden());
    await page.keyboard.press('Escape');
    await click('use-sample');
    await el('wave-workspace').waitFor();
    await el('range-start').fill('0.2');
    await el('range-start').press('Enter');
    assert.deepEqual(await invoke('status'), denied);
    await click('assistant-button');
    await el('assistant-allow').evaluate((b) => b.click());
    assert.deepEqual(await tools(), onlyStatus);
    await page.keyboard.press('Escape');
    await allow();
    assert.deepEqual(await tools(), [
      'fonetica_cancel',
      'fonetica_result',
      'fonetica_status',
      'fonetica_transcribe',
    ]);
    const ready = await invoke('status');
    assert.equal(ready.start_seconds, 0.2);
    assert.equal(ready.language, 'ca');
    assert.equal(ready.can_transcribe, true);
    assert.equal((await invoke('result')).status, 'ready');
    // Chromium may reject invalid input before dispatching the tool.
    const rejected = await invoke('transcribe', { source_id: 'other' }).catch(() => null);
    if (rejected) assert.equal(rejected.error, 'invalid_input');
    assert.equal(submissions, 0);
    const started = await Promise.all([invoke('transcribe'), invoke('transcribe')]);
    assert(
      started.some((r) => ['queued', 'running', 'completed'].includes(r.status)),
      JSON.stringify(started)
    );
    assert.equal(submissions, 1);
    const complete = await waitForJob();
    assert.equal(complete.status, 'completed', JSON.stringify(complete));
    assert(complete.result_available);
    assert(!complete.can_cancel);
    assert.equal((await invoke('transcribe')).status, 'completed');
    assert.equal(submissions, 1);
    const first = await invoke('result', { limit: 1, detail: 'words' });
    assert.equal(first.words.length, 1);
    assert.equal(first.next_offset, 1);
    assert.equal(first.time_reference, 'original_audio');
    assert(first.words[0].start_seconds >= 0.2);
    assert(first.untrusted_content);
    assert(first.text.length);
    const rest = await invoke('result', { offset: first.next_offset });
    assert.equal(rest.next_offset, null);
    assert(rest.text.length);
    assert((first.ipa + rest.ipa).length > 0);
    assert(!('words' in rest));
    for (const value of [...started, ready, complete, first, rest]) {
      assert(
        !/source_id|submission_id|example_text|\.wav|audio_url|preview|\.json|sha256|metadata|private/.test(
          JSON.stringify(value)
        )
      );
    }
    await el('result-workspace').waitFor();
    await click('assistant-stop');
    assert.deepEqual(await tools(), onlyStatus);
    assert.deepEqual(await invoke('status'), denied);
    await allow();
    assert.deepEqual(await tools(), ['fonetica_result', 'fonetica_status']);
    assert.equal((await invoke('status')).access, 'read_only');
    assert.equal((await invoke('result', { limit: 1 })).text, first.text);
    // An in-flight result may not escape after the user revokes access.
    let release;
    const gate = new Promise((resolve) => {
      release = resolve;
    });
    const matcher = '**/transcript?*detail=words*';
    await page.route(matcher, async (route) => {
      await gate;
      await route.continue().catch(() => {});
    });
    const requested = page.waitForRequest(matcher);
    const reading = invoke('result', { detail: 'words' }).catch(() => null);
    await requested;
    await el('handle-start').press('ArrowRight');
    release();
    const stale = await reading;
    assert(!stale || stale.access === 'not_granted');
    await page.unroute(matcher);
    assert.deepEqual(await tools(), onlyStatus);
    await allow();
    assert.equal((await invoke('result')).status, 'ready');
    assert(Math.abs((await invoke('status')).start_seconds - 0.3) < 1e-8);
    await el('language').selectOption('es');
    assert.deepEqual(await tools(), onlyStatus);
    await allow();
    await invoke('transcribe');
    const cancel = await invoke('cancel');
    assert(['cancelled', 'queued', 'running'].includes(cancel.status), JSON.stringify(cancel));
    assert.equal((await waitForJob()).status, 'cancelled');
    await click('replace-file');
    assert.deepEqual(await tools(), onlyStatus);
    assert.deepEqual(await invoke('status'), denied);
    assert.equal(submissions, 2);
    // The operator may disable the feature while a tab is still open.
    await click('use-sample');
    await el('wave-workspace').waitFor();
    await allow();
    await page.route('**/api/jobs', (route) =>
      route.request().method() === 'POST'
        ? route.fulfill({ status: 403, json: { error: 'MCP està desactivat.' } })
        : route.continue()
    );
    await invoke('transcribe').catch(() => null);
    await el('assistant-button').waitFor({ state: 'hidden' });
    assert.deepEqual(await tools(), []);
    await page.unroute('**/api/jobs');
    // A configured paid provider requires a manual action in the normal UI.
    await page.route('**/api/status', (route) =>
      route.fulfill({ json: { ...info, whisper_provider: 'openai' } })
    );
    await page.reload();
    await click('use-sample');
    await el('wave-workspace').waitFor();
    await click('assistant-button');
    assert(await el('assistant-allow').isHidden());
    assert.match(await el('assistant-info').textContent(), /Whisper en línia/);
    assert.deepEqual(await tools(), onlyStatus);
    assert.deepEqual(errors, []);
    console.log(
      'Native WebMCP OK, Chromium',
      browser.version(),
      '· scoped access, idempotency, CPU, words, revocation and cancellation'
    );
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
