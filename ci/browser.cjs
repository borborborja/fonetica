/** Functional browser smoke test for an isolated local CPU deployment.
 * Run with a fresh browser context only. No external transcription API.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const playwright = require('playwright');

const base = new URL(process.argv[2] || 'http://127.0.0.1:8765/');
const kind = process.argv[3] || 'chromium';
const small = process.argv[4] === 'mobile';
const microphone = process.env.FONETICA_FAKE_MIC;
assert(['localhost', '127.0.0.1'].includes(base.hostname));

async function main() {
  if (microphone) {
    assert.equal(kind, 'chromium');
    await fs.access(microphone);
  }
  const browser = await playwright[kind].launch(
    microphone
      ? {
          args: [
            '--use-fake-device-for-media-stream',
            '--use-fake-ui-for-media-stream',
            '--use-file-for-fake-audio-capture=' + microphone,
          ],
        }
      : {}
  );
  const context = await browser.newContext({
    locale: 'ca-ES',
    viewport: small ? { width: 390, height: 844 } : { width: 1366, height: 840 },
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  page.setDefaultTimeout(20000);
  const el = (id) => page.locator('#' + id);
  const click = (id) => el(id).click();
  async function noOverflow() {
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    assert(width <= page.viewportSize().width, 'Unexpected horizontal scroll at ' + width);
    assert.deepEqual(errors, []);
  }
  async function results() {
    await el('result-workspace').waitFor({ state: 'visible', timeout: 180000 });
    await page.locator('.sentence-edit').first().waitFor();
    assert((await page.locator('.profile-phoneme').count()) > 0);
    await noOverflow();
  }
  async function download(choice) {
    await click('export-button');
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.locator('[data-export="' + choice + '"]').click(),
    ]);
    assert(!(await download.failure()));
    const bytes = await fs.readFile(await download.path());
    assert(bytes.length > 10);
    return bytes.toString('utf8');
  }
  try {
    const status = await (await context.request.get(new URL('/api/status', base).href)).json();
    assert.equal(status.storage_mode, 'ephemeral');
    assert.equal(status.whisper_provider, 'local');
    assert.equal(status.ready, true);
    await page.goto(base.href);
    await el('use-sample').waitFor({ state: 'visible' });
    await noOverflow();
    if (status.mcp_enabled) {
      await click('assistant-button');
      await el('assistant-dialog').waitFor({ state: 'visible' });
      assert(await el('assistant-allow').isHidden());
      assert(!(await el('assistant-info').textContent()).includes('undefined'));
      if (await page.evaluate(() => !document.modelContext?.registerTool)) {
        assert(await el('assistant-guide').evaluate((node) => node.open));
      }
      await noOverflow();
      await page.keyboard.press('Escape');
    } else {
      assert(await el('assistant-button').isHidden());
    }
    await click('help-button');
    await el('help-dialog').waitFor({ state: 'visible' });
    await page.keyboard.press('Escape');
    await click('use-sample');
    await el('wave-workspace').waitFor({ state: 'visible' });
    await noOverflow();
    await click('zoom-in');
    await el('handle-start').waitFor({ state: 'hidden' });
    // A keyboard user can focus the start handle in the same event loop
    // turn as the zoom reset, before the next canvas animation frame.
    const restored = await el('select-all').evaluate((button) => {
      button.click();
      const handle = document.getElementById('handle-start');
      handle.focus();
      return !handle.hidden && document.activeElement === handle;
    });
    assert(restored, 'Resetting the zoom must immediately restore keyboard access to the handles');
    const midpoint = await page.evaluate(() => (window.WaveEditor.source().duration / 2).toFixed(2));
    await el('range-start').fill(midpoint);
    await el('range-start').press('Enter');
    await click('zoom-in');
    await el('handle-start').press('Home');
    await page.keyboard.press('ArrowRight');
    assert.equal(await el('range-start').inputValue(), '00:00.1', 'Keep keyboard focus while panning');
    await click('select-all');
    await el('range-start').fill('0,2');
    await el('range-start').press('Enter');
    assert.equal(await el('range-start').inputValue(), '00:00.2');
    await el('handle-start').press('ArrowRight');
    assert.equal(await el('range-start').inputValue(), '00:00.3');
    assert.equal(await el('handle-start').getAttribute('aria-valuenow'), '0.30');
    await click('global-play');
    await page.waitForFunction(() => !document.getElementById('source-player').paused);
    await click('global-play');
    await click('loop');
    assert.equal(await el('loop').getAttribute('aria-pressed'), 'true');
    await click('loop');
    console.log('PASS', kind, 'audio, selection and playback');
    // Drop confirmation after admission, then drop a progress response.
    // The browser must discover the exact job without replaying the POST.
    let dropped = false,
      lostConfirmation = false,
      created = 0;
    page.on('request', (req) => {
      if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/jobs') created++;
    });
    await page.route('**/api/jobs', async (route) => {
      if (route.request().method() === 'POST' && !lostConfirmation) {
        lostConfirmation = true;
        const upstream = await route.fetch();
        assert.equal(upstream.status(), 202);
        return route.abort();
      }
      return route.continue();
    });
    await page.route('**/api/jobs/*/progress', (route) => {
      if (!dropped) {
        dropped = true;
        return route.abort();
      }
      return route.continue();
    });
    await click('process');
    await el('processing-state').waitFor({ state: 'visible' });
    await noOverflow();
    await results();
    assert(lostConfirmation);
    assert(dropped);
    assert.equal(created, 1);
    console.log('PASS', kind, 'real inference and recovery after lost polling response');
    await click('play-reading');
    await page.locator('.sentence-card.playing').first().waitFor({ state: 'visible' });
    assert.equal(await el('play-reading').getAttribute('aria-pressed'), 'true');
    await click('play-reading');
    assert.equal(await el('play-reading').getAttribute('aria-pressed'), 'false');
    await page.locator('.sentence-play').first().click();
    await page.waitForFunction(() => !document.getElementById('shared-player').paused);
    await page.locator('.sentence-play').first().click();
    await click('sensitivity-button');
    await page.locator('[data-profile=exploratory]').click();
    assert.equal(await el('sensitivity-current').textContent(), 'Exploratori');
    await page.locator('.profile-phoneme').first().click();
    await page.locator('.alternative-item').first().waitFor({ state: 'visible' });
    await click('listen-alternative');
    await page.keyboard.press('Escape');
    await page.locator('.sentence-edit').first().click();
    await el('edit-spelling').fill('ProvaÇ');
    await click('save-reading');
    await el('editor-dialog').waitFor({ state: 'hidden' });
    let saveRequests = 0;
    await page.route('**/api/jobs/*/reading', (route) =>
      ++saveRequests === 1 ? route.abort() : route.continue()
    );
    await page.locator('.sentence-check').first().click();
    await el('strictness').press('End');
    await page.waitForFunction(() => document.getElementById('save-state').textContent === 'Desat');
    assert(saveRequests >= 2);
    await el('search-reading').fill('ProvaÇ');
    await page.waitForFunction(() => document.querySelectorAll('.sentence-card').length === 1);
    await el('search-reading').fill('');
    await page.reload();
    await results();
    assert.equal(await el('sensitivity-current').textContent(), 'Exploratori');
    assert.equal(await el('strictness').inputValue(), '100');
    assert.equal(await page.locator('.sentence-check').first().getAttribute('aria-pressed'), 'true');
    assert.match(await page.locator('.sentence-text').first().textContent(), /ProvaÇ/);
    await click('only-pending');
    assert.equal(await page.locator('.sentence-check[aria-pressed=true]').count(), 0);
    await click('only-pending');
    await click('view-interpreted');
    assert.doesNotMatch(await page.locator('.sentence-text').first().textContent(), /ProvaÇ/);
    await click('view-produced');
    console.log('PASS', kind, 'profiles, listening, search, edits, reviewed state and reload');
    assert.match(await download('text'), /ProvaÇ/);
    assert.match(await download('csv'), /ProvaÇ/);
    assert.match(await download('sensitivity-csv'), /Conservador/);
    const srt = await download('srt');
    assert.match(srt, /ProvaÇ/);
    assert.match(srt, /^1\r?\n00:00:0\d,\d{3} --> /);
    assert(!srt.startsWith('1\r\n00:00:00,0'));
    const record = JSON.parse(await download('json'));
    assert.equal(record.status, 'completed');
    assert.equal(record.metadata.kind, 'synthetic');
    assert.equal(record.sensitivity_view.profile, 'exploratory');
    assert.equal(record.reading_view.reviewed.length, 1);
    assert(Math.abs(record.clip.start_seconds - 0.3) < 0.00001);
    assert.equal(record.models.phoneticxeus.ipa, record.sensitivity_data.profiles.standard.ipa);
    assert(Object.values(record.reading_view.overrides).includes('ProvaÇ'));
    for (const model of Object.values(record.models)) assert.equal(model.input_sha256, record.audio.sha256);
    console.log('PASS', kind, 'TXT, review CSV, profile CSV, timed SRT and full JSON');
    await click('process');
    await click('cancel-job');
    await el('empty-title').waitFor({ state: 'visible', timeout: 30000 });
    assert.equal(await el('empty-title').textContent(), 'Transcripció aturada');
    assert(await el('process').isEnabled());
    await click('sessions-button');
    await page.locator('#history-list .history-item').filter({ hasText: 'Feta' }).first().click();
    await results();
    assert.match(await page.locator('.sentence-text').first().textContent(), /ProvaÇ/);
    await click('end-session-button');
    await click('confirm-end-session');
    await el('drop-zone').waitFor({ state: 'visible' });
    const jobs = await (await context.request.get(new URL('/api/jobs', base).href)).json();
    assert.deepEqual(jobs, []);
    await noOverflow();
    console.log('PASS', kind, 'cancellation, history and deletion');
    if (microphone) {
      let uploads = 0;
      page.on('request', (req) => {
        if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/sources') uploads++;
      });
      for (const discard of [true, false]) {
        await click('record-button');
        await el('record-stop').waitFor({ state: 'visible' });
        await page.waitForFunction(() => document.getElementById('record-clock').textContent !== '00:00');
        await click('record-stop');
        await el('record-use').waitFor({ state: 'visible' });
        assert.match(await el('record-player').getAttribute('src'), /^blob:/);
        assert.equal(uploads, 0);
        if (discard) {
          await click('record-close');
          await page.waitForFunction(() => !document.getElementById('record-player').hasAttribute('src'));
        }
      }
      const [response] = await Promise.all([
        page.waitForResponse((resp) => new URL(resp.url()).pathname === '/api/sources'),
        click('record-use'),
      ]);
      const source = await response.json();
      assert.equal(response.status(), 201);
      assert(source.duration > 0.3 && source.waveform.peaks.some((v) => v > 0.01));
      assert.equal(uploads, 1);
      await el('wave-workspace').waitFor({ state: 'visible' });
      await click('global-play');
      await page.waitForFunction(() => !document.getElementById('source-player').paused);
      await click('global-play');
      await click('end-session-button');
      await click('confirm-end-session');
      await el('drop-zone').waitFor({ state: 'visible' });
      await noOverflow();
      console.log('PASS', kind, 'simulated microphone, private preview, discard, upload and playback');
    }
  } catch (error) {
    console.error('Page errors', errors);
    console.error('Visible UI', (await page.locator('body').innerText()).slice(-900));
    throw error;
  } finally {
    await browser.close();
  }
}
main().catch((error) => {
  console.error(error);
  process.exit(1);
});
