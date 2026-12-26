window.ReadingView = (() => {
  const $ = (id) => document.getElementById(id);
  const pageSize = 20;
  const flagged = AppState.flagged;
  let record = null,
    sentences = [],
    overrides = {},
    reviewed = new Set(),
    view = 'produced';
  let activeSentence = null,
    selected = null,
    dirty = false,
    revision = 0,
    saveTimer,
    searchTimer;
  let pending = Promise.resolve(),
    limit = pageSize,
    onlyMarked = false,
    onlyPending = false,
    failures = 0;
  const unitNodes = new Map();
  const value = (unit) => (Object.hasOwn(overrides, unit.id) ? overrides[unit.id] : unit.text);
  const strictness = () => Number($('strictness').value);

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function button(className, label, icon, click) {
    const node = element('button', className);
    node.type = 'button';
    node.title = label;
    node.setAttribute('aria-label', label);
    if (icon) node.innerHTML = '<svg class="icon" aria-hidden="true"><use href="#i-' + icon + '"/></svg>';
    node.addEventListener('click', click);
    return node;
  }
  function groupWords(words) {
    const groups = [];
    let group = [];
    for (const word of words) {
      const previous = group.at(-1);
      if (
        group.length &&
        (word.start - previous.end > 0.65 || group.length >= 22 || word.end - group[0].start > 14)
      ) {
        groups.push(group);
        group = [];
      }
      group.push(word);
      if (/[.!?…][”"’')\]]*$/.test(word.reference || '')) {
        groups.push(group);
        group = [];
      }
    }
    if (group.length) groups.push(group);
    return groups.map((items, index) => ({
      id: 'phrase' + index,
      key: items[0].id,
      index,
      words: items,
      start: Math.max(0, Math.min(...items.map((w) => w.start))),
      end: Math.max(...items.map((w) => w.end)),
      ipa: items.map((w) => w.ipa || '∅').join(' '),
      interpreted: items.map((w) => w.reference).join(' '),
      units: items.flatMap((w) => w.units || []),
    }));
  }
  function producedText(sentence) {
    if (!sentence.words.length) return sentence.interpreted;
    return sentence.words.map((w) => w.units?.map(value).join('') || '⟦sense sons assignats⟧').join(' ');
  }
  function displayText(sentence) {
    return view === 'interpreted' ? sentence.interpreted : producedText(sentence);
  }
  function buildSentences(next) {
    if (next.reading?.words?.length) return groupWords(next.reading.words);
    const ipa = next.models?.phoneticxeus?.ipa;
    const support = next.models?.whisper;
    if (!ipa && support?.words?.length) {
      return groupWords(
        support.words.map((w, i) => ({
          id: 'fallback' + i,
          reference: w.word.trim(),
          ipa: '',
          start: w.start,
          end: w.end,
          units: [],
        }))
      );
    }
    if (ipa || support?.text)
      return [
        {
          id: 'phrase0',
          index: 0,
          words: [],
          units: [],
          start: 0,
          end: next.audio?.duration_seconds || 0,
          ipa: ipa || '',
          interpreted: support?.text || 'Transcripció fonètica sense text de suport.',
        },
      ];
    return [];
  }
  function isMarked(unit) {
    return flagged(unit.loss, strictness());
  }
  function markUnit(node, unit) {
    node.textContent = value(unit);
    node.classList.toggle('approximation', isMarked(unit));
    node.classList.toggle('manually-edited', Object.hasOwn(overrides, unit.id));
  }
  function renderSentence(sentence) {
    const number = sentence.index + 1;
    const card = element('article', 'sentence-card');
    card.dataset.phrase = sentence.id;
    card.classList.toggle('playing', activeSentence === sentence.id);
    card.classList.toggle('reviewed', reviewed.has(sentence.key));
    const listen = () => window.AppPlayer.playSentence(sentence);
    const index = element('span', 'sentence-index', String(number).padStart(2, '0'));
    const controls = element('div', 'sentence-controls');
    const play = button('sentence-play', 'Escolta la frase ' + number, 'play', listen);
    const time = element(
      'span',
      'sentence-time',
      WaveEditor.clock(sentence.start, true) + ' – ' + WaveEditor.clock(sentence.end, true)
    );
    controls.append(play, time);
    const body = element('div', 'sentence-body');
    const text = button('sentence-text', 'Escolta el text de la frase ' + number, null, listen);
    text.removeAttribute('aria-label');
    if (view === 'interpreted' || !sentence.words.length) text.textContent = sentence.interpreted;
    else
      for (const word of sentence.words) {
        if (!word.units?.some((unit) => value(unit))) {
          const gap = element('span', 'word-gap', '∅');
          gap.title = 'Sense sons assignats o sense grafia · ' + word.reference;
          gap.setAttribute('role', 'img');
          gap.setAttribute('aria-label', gap.title);
          text.append(gap, document.createTextNode(' '));
          continue;
        }
        const wordNode = element('span', 'word');
        for (const unit of word.units) {
          const span = element('span');
          span.dataset.unit = unit.id;
          markUnit(span, unit);
          unitNodes.set(unit.id, { span, unit });
          span.title = 'AFI: ' + (unit.ipa || '∅') + ' · ' + unit.reason;
          wordNode.append(span);
        }
        text.append(wordNode, document.createTextNode(' '));
      }
    body.append(text);
    if (record.models?.phoneticxeus?.ipa && SensitivityView.showOriginal()) {
      const ipa = element('div', 'sentence-ipa');
      ipa.append(
        element('span', 'sentence-ipa-label', 'AFI original'),
        document.createTextNode('[' + sentence.ipa + ']')
      );
      body.append(ipa);
    }
    const comparison = SensitivityView.renderSentence(sentence, sentence.index, sentences);
    if (comparison) body.append(comparison);
    const actions = element('div', 'sentence-actions');
    if (record.reading && sentence.units.length) {
      actions.append(
        button('icon-button sentence-edit', 'Revisa les grafies de la frase ' + number, 'edit', () =>
          openEditor(sentence)
        )
      );
    }
    if (record.reading && sentence.key) {
      const check = button(
        'icon-button sentence-check',
        'Marca com a revisada la frase ' + number,
        'check-circle',
        () => {
          if (reviewed.has(sentence.key)) reviewed.delete(sentence.key);
          else reviewed.add(sentence.key);
          check.setAttribute('aria-pressed', String(reviewed.has(sentence.key)));
          card.classList.toggle('reviewed', reviewed.has(sentence.key));
          markDirty();
          if (onlyPending) render();
          else counts();
        }
      );
      check.setAttribute('aria-pressed', String(reviewed.has(sentence.key)));
      actions.append(check);
    }
    card.append(index, controls, body, actions);
    return card;
  }
  function counts() {
    let marked = 0;
    const strict = strictness();
    for (const sentence of sentences) {
      sentence.marked = 0;
      for (const unit of sentence.units) if (flagged(unit.loss, strict)) sentence.marked++;
      marked += sentence.marked;
    }
    const left = sentences.length - reviewed.size;
    $('strictness-value').value = strict;
    $('marked-count').textContent = marked + (marked === 1 ? ' aproximació' : ' aproximacions');
    $('only-marked').title = 'Mostra només frases amb aproximacions';
    $('review-count').textContent = left + (left === 1 ? ' pendent' : ' pendents');
    $('only-pending').title = 'Mostra només les frases pendents de revisar';
    $('only-marked').setAttribute('aria-pressed', String(onlyMarked));
    $('only-pending').setAttribute('aria-pressed', String(onlyPending));
    $('result-footnote').hidden = !record?.reading || view === 'interpreted';
  }
  function render() {
    const parent = $('sentences');
    unitNodes.clear();
    parent.replaceChildren();
    if (!sentences.length) return;
    counts();
    const search = AppState.searchKey($('search-reading').value);
    const filtered = sentences.filter((s) => {
      if ((onlyMarked && !s.marked) || (onlyPending && reviewed.has(s.key))) return false;
      if (!search) return true;
      return [s.interpreted, s.ipa, s.ipa.replaceAll(' ', ''), producedText(s)].some((t) =>
        AppState.searchKey(t).includes(search)
      );
    });
    const fragment = document.createDocumentFragment();
    for (const sentence of filtered.slice(0, limit)) fragment.append(renderSentence(sentence));
    parent.append(fragment);
    $('filter-info').hidden = filtered.length === sentences.length;
    $('filter-info').textContent = filtered.length
      ? filtered.length + ' de ' + sentences.length + ' frases'
      : 'No hi ha frases que coincideixin amb aquests filtres.';
    $('show-more').hidden = filtered.length <= limit;
    $('show-more').textContent = 'Mostra més frases (' + Math.max(0, filtered.length - limit) + ')';
    const elapsed = Number.isFinite(record.elapsed_seconds)
      ? ' · ' +
        record.elapsed_seconds.toLocaleString('ca-ES', { maximumFractionDigits: 1 }) +
        ' s de processament'
      : '';
    const lang = record.metadata?.language === 'es' ? 'Castellà' : 'Català';
    $('result-meta').textContent =
      lang + ' · ' + sentences.length + (sentences.length === 1 ? ' frase' : ' frases') + elapsed;
  }
  function renderEditor() {
    if (!selected?.sentence) return;
    const parent = $('editor-segments');
    parent.replaceChildren();
    for (const word of selected.sentence.words) {
      const group = element('span', 'editor-word');
      for (const unit of word.units || []) {
        const node = button(
          'editor-unit',
          'Revisa ' + (value(unit) || 'omissió') + ', AFI ' + (unit.ipa || '∅'),
          null,
          () => selectUnit(word, unit, true)
        );
        node.textContent = value(unit) || '◦';
        node.classList.toggle('approximation', isMarked(unit));
        node.classList.toggle('active', selected?.unit?.id === unit.id);
        node.setAttribute('aria-pressed', String(selected?.unit?.id === unit.id));
        group.append(node);
      }
      parent.append(group);
    }
  }
  function selectUnit(word, unit, focus = false) {
    selected = { ...selected, word, unit };
    $('segment-editor').hidden = false;
    $('edit-title').textContent = 'Paraula de suport · ' + word.reference;
    $('edit-ipa').textContent = '[' + (unit.ipa || '∅') + '] · paraula [' + (word.ipa || '∅') + ']';
    $('edit-reason').textContent = unit.reason;
    $('edit-spelling').value = value(unit);
    $('edit-origin').textContent = 'Original · ' + (unit.text || 'omissió');
    $('reset-spelling').disabled = !Object.hasOwn(overrides, unit.id);
    renderEditor();
    if (focus) {
      $('edit-spelling').focus();
      $('edit-spelling').select();
    }
  }
  function openEditor(sentence) {
    window.AppPlayer.pause(true);
    selected = { sentence };
    $('editor-sentence').textContent = sentence.interpreted;
    $('reading-message').textContent = '';
    const unit = sentence.units.find(isMarked) || sentence.units[0];
    const word = sentence.words.find((w) => w.units?.includes(unit));
    selectUnit(word, unit);
    $('editor-dialog').showModal();
  }
  function markDirty() {
    dirty = true;
    revision++;
    failures = 0;
    $('save-state').textContent = 'Desant…';
    $('reading-message').textContent = '';
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => save().catch(showError), 500);
  }
  function showError(error) {
    $('save-state').textContent = 'Pendent de desar';
    $('reading-message').textContent = error.message;
    if (!$('editor-dialog').open && failures <= 1)
      window.Fonetica.toast('No s’han pogut desar els canvis. Revisa la connexió.');
  }
  function open(next, force = false) {
    if (!force && record?.id === next.id && record?.reading?.version === next.reading?.version) return;
    clearTimeout(saveTimer);
    clearTimeout(searchTimer);
    record = next;
    overrides = { ...(next.reading_view?.overrides || {}) };
    dirty = false;
    selected = null;
    revision++;
    failures = 0;
    sentences = buildSentences(next);
    AppState.profileBounds(
      sentences,
      next.sensitivity?.baseline_matches_original ? next.sensitivity.profiles?.standard?.events : null
    );
    const keys = new Set(sentences.map((s) => s.key));
    reviewed = new Set((next.reading_view?.reviewed || []).filter((key) => keys.has(key)));
    limit = pageSize;
    onlyPending = onlyMarked = false;
    $('search-reading').value = '';
    $('strictness').value = next.reading_view?.strictness ?? 60;
    $('strictness').disabled = !next.reading;
    $('only-marked').hidden = $('only-pending').hidden = !next.reading;
    $('view-produced').disabled = !next.reading;
    $('view-interpreted').disabled = !next.models?.whisper?.text;
    $('export-button').disabled = !sentences.length;
    $('save-state').textContent = '';
    setView(!next.reading && next.models?.whisper?.text ? 'interpreted' : 'produced');
  }
  async function save() {
    clearTimeout(saveTimer);
    if (!record?.reading || !dirty) return;
    const id = record.id,
      rev = revision;
    const body = {
      language: record.reading.language,
      strictness: strictness(),
      overrides: { ...overrides },
      reviewed: [...reviewed],
    };
    pending = pending
      .catch(() => {})
      .then(async () => {
        if (record?.id !== id || rev !== revision || !dirty) return;
        try {
          await window.Fonetica.api('/api/jobs/' + id + '/reading', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Prova-Local': '1', Prefer: 'return=minimal' },
            body: JSON.stringify(body),
          });
        } catch (error) {
          if (record?.id !== id || rev !== revision) return;
          if ((!error.status || error.status >= 500) && failures < 5) {
            const delay = 1500 * 2 ** failures++;
            clearTimeout(saveTimer);
            saveTimer = setTimeout(() => save().catch(showError), delay);
          }
          throw error;
        }
        if (record?.id === id && revision === rev) {
          record.reading_view = body;
          dirty = false;
          failures = 0;
          $('save-state').textContent = 'Desat';
          $('reading-message').textContent = 'Canvis desats. L’AFI original es conserva.';
        }
      });
    return pending;
  }
  function setView(next) {
    view = next;
    for (const [id, type] of [
      ['view-produced', 'produced'],
      ['view-interpreted', 'interpreted'],
    ]) {
      $(id).classList.toggle('active', view === type);
      $(id).setAttribute('aria-pressed', String(view === type));
    }
    render();
  }
  function setActive(id) {
    if (id === activeSentence) return;
    activeSentence = id;
    document.querySelectorAll('.sentence-card').forEach((card) => {
      const current = card.dataset.phrase === id;
      card.classList.toggle('playing', current);
      card.querySelector('.sentence-play').setAttribute('aria-pressed', String(current));
    });
  }
  function follow(time) {
    let a = 0,
      b = sentences.length;
    while (a < b) {
      const m = (a + b) >> 1;
      if (sentences[m].bounds.right <= time) a = m + 1;
      else b = m;
    }
    const sentence = sentences[a];
    if (!sentence || sentence.id === activeSentence) return;
    const filtered = onlyMarked || onlyPending || $('search-reading').value.trim();
    if (!filtered && a >= limit) {
      limit = a + pageSize;
      render();
    }
    setActive(sentence.id);
    if (filtered || document.querySelector('dialog[open]')) return;
    const card = document.querySelector('.sentence-card.playing');
    if (!card) return;
    const box = card.getBoundingClientRect();
    const header = document.querySelector('.results-heading').getBoundingClientRect();
    if (box.top < Math.min(120, header.bottom) || box.bottom > innerHeight - 12) {
      card.scrollIntoView({
        block: 'center',
        behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
      });
    }
  }
  function textExport() {
    return sentences
      .map((s, i) => {
        const lines = [
          String(i + 1).padStart(2, '0') +
            '  ' +
            WaveEditor.clock(s.start, true) +
            ' — ' +
            WaveEditor.clock(s.end, true),
          displayText(s),
        ];
        if (record.models?.phoneticxeus?.ipa)
          lines.push('AFI original: [' + s.ipa + ']', ...SensitivityView.exportLines(s, i, sentences));
        return lines.join('\n');
      })
      .join('\n\n');
  }
  function srtExport() {
    return AppState.subtitles(
      sentences,
      displayText,
      record.clip?.start_seconds || 0,
      record.audio?.duration_seconds
    );
  }
  function edit(value) {
    const unit = selected?.unit;
    if (!unit) return;
    if (value === unit.text) delete overrides[unit.id];
    else overrides[unit.id] = value;
    $('reset-spelling').disabled = !Object.hasOwn(overrides, unit.id);
    const node = unitNodes.get(unit.id);
    if (node) markUnit(node.span, unit);
    const editor = $('editor-segments').querySelector('.active');
    if (editor) editor.textContent = value || '◦';
    markDirty();
  }
  $('editor-dialog').addEventListener('close', () => {
    selected = null;
    window.AppPlayer.pause(true);
    render();
  });
  $('strictness').addEventListener('input', () => {
    if (onlyMarked) render();
    else {
      counts();
      for (const { span, unit } of unitNodes.values()) span.classList.toggle('approximation', isMarked(unit));
    }
    markDirty();
  });
  $('view-produced').addEventListener('click', () => setView('produced'));
  $('view-interpreted').addEventListener('click', () => setView('interpreted'));
  $('show-more').addEventListener('click', () => {
    limit += pageSize;
    render();
  });
  $('only-marked').addEventListener('click', () => {
    onlyMarked = !onlyMarked;
    limit = pageSize;
    render();
  });
  $('only-pending').addEventListener('click', () => {
    onlyPending = !onlyPending;
    limit = pageSize;
    render();
  });
  $('search-reading').addEventListener('input', () => {
    clearTimeout(searchTimer);
    limit = pageSize;
    searchTimer = setTimeout(render, 160);
  });
  $('edit-spelling').addEventListener('input', () => edit($('edit-spelling').value));
  $('reset-spelling').addEventListener('click', () => {
    if (selected?.unit) {
      $('edit-spelling').value = selected.unit.text;
      edit(selected.unit.text);
    }
  });
  $('save-reading').addEventListener('click', () =>
    save()
      .then(() => $('editor-dialog').close())
      .catch(showError)
  );
  $('listen-word').addEventListener('click', () => {
    if (selected?.word) window.AppPlayer.playSentence({ ...selected.word, id: null });
  });
  return {
    open,
    save,
    refresh: render,
    flagged,
    isDirty: () => dirty,
    setActive,
    follow,
    isActive: (id) => !!id && id === activeSentence,
    textExport,
    srtExport,
    groupWords,
    record: () => record,
  };
})();
