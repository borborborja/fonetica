window.SensitivityView = (() => {
  const $ = (id) => document.getElementById(id);
  const descriptions = {
    conservative: 'Prioritza les emissions amb més suport en les prediccions.',
    standard: 'Conserva la descodificació original, sense cap ajust d’emissió.',
    exploratory: 'Fa aflorar emissions més febles; també pot afegir sons que cal revisar.',
  };
  let record = null,
    profile = 'standard',
    compare = true,
    cacheKey = null,
    pollTimer,
    saveTimer,
    context = null,
    saveRevision = 0,
    saving = Promise.resolve(),
    dirty = false,
    failures = 0;
  const alternativesCache = new Map();
  const display = (phone) => (phone?.startsWith('<') ? '⟦?⟧' : phone);
  const post = (data) => ({
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Prova-Local': '1' },
    body: JSON.stringify(data),
  });
  const ready = () => !!record?.sensitivity?.available;
  function refresh() {
    window.ReadingView?.refresh();
  }
  function closeMenu() {
    const panel = $('sensitivity-panel');
    if (panel.open) panel.close();
    $('sensitivity-button').setAttribute('aria-expanded', 'false');
  }
  function toggleMenu() {
    if ($('sensitivity-button').disabled) return;
    $('sensitivity-panel').showModal();
    $('sensitivity-button').setAttribute('aria-expanded', 'true');
  }
  function distinct() {
    return ready() && (profile !== 'standard' || record.sensitivity.baseline_matches_original === false);
  }
  function controls() {
    const data = record?.sensitivity,
      hasOriginal = !!record?.models?.phoneticxeus?.ipa;
    const available = ready();
    $('sensitivity-button').disabled = !hasOriginal;
    if (!hasOriginal) closeMenu();
    $('sensitivity-current').textContent = available
      ? data.profiles[profile].label
      : !hasOriginal
        ? 'Sense transcripció'
        : ['queued', 'running'].includes(data?.status)
          ? 'Preparant…'
          : 'Prepara els perfils';
    $('sensitivity-controls').hidden = !available;
    $('sensitivity-missing').hidden = available;
    $('export-sensitivity').disabled = !available;
    if (available) {
      $('compare-original').closest('label').hidden = !distinct();
      document.querySelectorAll('[data-profile]').forEach((button) => {
        button.classList.toggle('active', button.dataset.profile === profile);
        button.setAttribute('aria-pressed', String(button.dataset.profile === profile));
      });
      $('compare-original').checked = compare;
      $('profile-description').textContent = descriptions[profile];
      $('sensitivity-mismatch').hidden = data.baseline_matches_original !== false;
      $('sensitivity-status').textContent =
        'Perfils guardats · canvia de perfil sense tornar a processar l’àudio.';
    } else {
      const preparing = ['queued', 'running'].includes(data?.status);
      $('prepare-sensitivity').disabled =
        preparing || !['completed', 'partial', 'failed'].includes(record?.status);
      $('prepare-sensitivity').textContent = preparing
        ? 'Preparant els perfils…'
        : 'Prepara els perfils una vegada';
      const progress = data?.progress;
      $('sensitivity-prepare-message').textContent = preparing
        ? progress
          ? `Preparant les puntuacions · bloc ${progress.current} de ${progress.total}.`
          : data.message || 'En espera per preparar els perfils.'
        : data?.error ||
          data?.message ||
          'Aquesta sessió encara no té guardades les puntuacions alternatives.';
      $('sensitivity-status').textContent = '';
    }
  }
  function open(next) {
    const changed = record?.id !== next.id;
    const nextKey = next.sensitivity?.cache_key || null;
    const newData = changed || cacheKey !== nextKey;
    record = next;
    if (changed) {
      dirty = false;
      failures = 0;
      context = null;
      closeMenu();
      clearTimeout(pollTimer);
      clearTimeout(saveTimer);
      alternativesCache.clear();
      profile = next.sensitivity_view?.profile || 'standard';
      compare = next.sensitivity_view?.compare_original !== false;
      saveRevision++;
    }
    cacheKey = nextKey;
    if (!next.sensitivity?.profiles?.[profile] && ready()) profile = 'standard';
    controls();
    if (['queued', 'running'].includes(next.sensitivity?.status)) schedulePoll(next.id);
    return newData;
  }
  function schedulePoll(id, delay = 1400) {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      if (record?.id !== id) return;
      try {
        const data = await window.Fonetica.api('/api/jobs/' + id);
        if (record?.id === id) window.SensitivityView.onRecord(data);
      } catch (error) {
        if (record?.id !== id) return;
        $('sensitivity-status').textContent = error.message;
        if (![401, 403, 404].includes(error.status)) schedulePoll(id, Math.min(delay * 2, 10000));
      }
    }, delay);
  }
  async function prepare() {
    if (!record) return;
    const id = record.id;
    $('prepare-sensitivity').disabled = true;
    try {
      await window.ReadingView.save();
      const data = await window.Fonetica.api('/api/jobs/' + id + '/prepare-sensitivity', post({}));
      if (record?.id === id) window.SensitivityView.onRecord(data);
    } catch (error) {
      $('sensitivity-prepare-message').textContent = error.message;
      $('prepare-sensitivity').disabled = false;
    }
  }
  function persistSoon() {
    dirty = true;
    saveRevision++;
    failures = 0;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(
      () =>
        save().catch((error) => {
          $('sensitivity-status').textContent = error.message;
          if (failures <= 1) window.Fonetica.toast('El perfil no s’ha pogut desar.');
        }),
      450
    );
  }
  async function save() {
    clearTimeout(saveTimer);
    if (!ready() || !dirty) return;
    const id = record.id,
      rev = saveRevision,
      payload = { profile, compare_original: compare };
    saving = saving
      .catch(() => {})
      .then(async () => {
        if (record?.id !== id || !dirty || rev !== saveRevision) return;
        try {
          const data = await window.Fonetica.api('/api/jobs/' + id + '/sensitivity-view', post(payload));
          if (record?.id === id && rev === saveRevision) {
            record.sensitivity_view = data.sensitivity_view;
            dirty = false;
            failures = 0;
            $('sensitivity-status').textContent = 'Perfil desat.';
          }
        } catch (error) {
          if (record?.id !== id || rev !== saveRevision) return;
          if ((!error.status || error.status >= 500) && failures < 5) {
            clearTimeout(saveTimer);
            saveTimer = setTimeout(() => save().catch(() => {}), 1500 * 2 ** failures++);
          }
          throw error;
        }
      });
    return saving;
  }
  function lowerBound(events, value) {
    let a = 0,
      b = events.length;
    while (a < b) {
      const m = (a + b) >> 1;
      if (events[m].anchor_seconds < value) a = m + 1;
      else b = m;
    }
    return a;
  }
  function limits(sentence) {
    return sentence.bounds;
  }
  function sentenceEvents(sentence, index, sentences, key = profile) {
    if (!ready()) return [];
    const events = record.sensitivity.profiles[key].events;
    const { left, right } = limits(sentence, index, sentences);
    return events.slice(lowerBound(events, left), lowerBound(events, right));
  }
  function sentenceIPA(sentence, index, sentences) {
    return sentenceEvents(sentence, index, sentences)
      .map((e) => (e.phone.startsWith('<') ? '' : e.phone))
      .join('');
  }
  function renderSentence(sentence, index, sentences) {
    if (!ready()) return null;
    const section = document.createElement('div');
    section.className = 'profile-comparison';
    const heading = document.createElement('div');
    heading.className = 'profile-line-heading';
    const label = document.createElement('strong');
    label.textContent = distinct() ? 'AFI · ' + record.sensitivity.profiles[profile].label : 'AFI original';
    const events = sentenceEvents(sentence, index, sentences);
    const { left, right } = limits(sentence, index, sentences);
    const gaps = record.sensitivity.profiles[profile].removed;
    const removed = gaps.slice(lowerBound(gaps, left), lowerBound(gaps, right));
    const changes = events.filter((e) => e.change !== 'unchanged').length + removed.length;
    const count = document.createElement('span');
    count.className = 'profile-change-count';
    count.textContent = changes
      ? `${changes} ${changes === 1 ? 'diferència' : 'diferències'} respecte de l’estàndard`
      : record.sensitivity.baseline_matches_original
        ? 'Coincideix amb l’original'
        : 'Coincideix amb l’estàndard recalculat';
    heading.append(label);
    if (distinct()) heading.append(count);
    section.append(heading);
    const line = document.createElement('div');
    line.className = 'profile-phonemes';
    line.setAttribute('aria-label', 'AFI del perfil ' + record.sensitivity.profiles[profile].label);
    let previous = null;
    let wordIndex = 0;
    for (const event of events) {
      let gap = false;
      while (
        wordIndex + 1 < sentence.words.length &&
        event.anchor_seconds >= (sentence.words[wordIndex].end + sentence.words[wordIndex + 1].start) / 2
      ) {
        wordIndex++;
        gap = true;
      }
      if (previous && (gap || event.anchor_seconds - previous.anchor_seconds > 0.25))
        line.append(document.createTextNode(' '));
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'profile-phoneme';
      button.dataset.event = event.id;
      button.classList.toggle('changed', event.change !== 'unchanged');
      button.classList.toggle('uncertain', event.uncertain);
      button.textContent = display(event.phone);
      button.title = 'Veure alternatives de [' + event.phone + ']';
      button.setAttribute(
        'aria-label',
        `Alternatives de ${display(event.phone)}, perfil ${record.sensitivity.profiles[profile].label}`
      );
      button.addEventListener('click', () => showAlternatives(profile, event, sentence));
      line.append(button);
      previous = event;
    }
    if (!events.length) {
      const empty = document.createElement('span');
      empty.textContent = '⟦cap emissió en aquest perfil⟧';
      line.append(empty);
    }
    section.append(line);
    if (removed.length) {
      const omission = document.createElement('div');
      omission.className = 'profile-removed';
      omission.append(document.createTextNode('No apareixen en aquest perfil: '));
      for (const event of removed) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = display(event.phone);
        button.title = 'Veure alternatives de l’emissió estàndard';
        button.addEventListener('click', () => showAlternatives('standard', event, sentence));
        omission.append(button);
      }
      section.append(omission);
    }
    return section;
  }
  async function showAlternatives(key, event, sentence) {
    if (!ready()) return;
    window.AppPlayer.pause(true);
    const id = record.id;
    context = { sentence, event };
    $('alternatives-title').textContent = 'Alternatives de [' + display(event.phone) + ']';
    $('alternative-list').replaceChildren();
    $('phonetic-comparison').replaceChildren();
    $('alternative-scores').replaceChildren();
    $('alternative-score-details').open = false;
    $('alternatives-status').textContent = 'Carregant les puntuacions guardades…';
    $('alternatives-dialog').showModal();
    try {
      const cache = id + ':' + cacheKey + ':' + key + ':' + event.id;
      let data = alternativesCache.get(cache);
      if (!data) {
        data = await window.Fonetica.api(
          `/api/jobs/${id}/alternatives?profile=${key}&event=${encodeURIComponent(event.id)}`
        );
        alternativesCache.set(cache, data);
      }
      if (record?.id !== id || context?.event !== event || !$('alternatives-dialog').open) return;
      for (const [title, text] of [
        [
          'Estàndard sense ajust',
          data.reference ? '[' + display(data.reference.phone) + ']' : 'Sense emissió corresponent',
        ],
        ['Perfil ' + data.profile_label, '[' + display(data.event.phone) + ']'],
      ]) {
        const card = document.createElement('div');
        const label = document.createElement('span');
        label.textContent = title;
        const value = document.createElement('strong');
        value.textContent = text;
        card.append(label, value);
        $('phonetic-comparison').append(card);
      }
      data.event.alternatives.forEach((candidate, index) => {
        const row = document.createElement('div');
        row.className = 'alternative-item';
        row.classList.toggle('chosen', candidate.phone === data.event.phone);
        const rank = document.createElement('span');
        rank.className = 'rank';
        rank.textContent = String(index + 1).padStart(2, '0');
        const phone = document.createElement('span');
        phone.className = 'candidate';
        phone.textContent = '[' + candidate.phone + ']';
        const support = document.createElement('span');
        support.className = 'support';
        support.classList.toggle('close', candidate.close);
        support.textContent =
          index === 0 ? 'Primera opció' : candidate.close ? 'Alternativa propera' : 'Menys suport';
        row.append(rank, phone, support);
        $('alternative-list').append(row);
        const score = document.createElement('div');
        const a = document.createElement('span');
        a.textContent = '[' + candidate.phone + ']';
        const b = document.createElement('span');
        b.textContent = candidate.score.toFixed(4);
        score.append(a, b);
        $('alternative-scores').append(score);
      });
      $('alternatives-status').textContent = data.event.uncertain
        ? 'Hi ha competència entre emissions en aquest punt. Escolta el context per contrastar-les.'
        : 'Puntuacions recuperades de la sessió, sense tornar a executar el model.';
    } catch (error) {
      $('alternatives-status').textContent = error.message;
    }
  }
  function exportLines(sentence, index, sentences) {
    if (!ready()) return [];
    return [
      'Perfil ' +
        record.sensitivity.profiles[profile].label +
        ': [' +
        sentenceIPA(sentence, index, sentences) +
        ']',
    ];
  }
  document.addEventListener('DOMContentLoaded', () => {
    const panel = $('sensitivity-panel'),
      button = $('sensitivity-button');
    button.addEventListener('click', (event) => {
      event.preventDefault();
      toggleMenu();
    });
    $('close-sensitivity').addEventListener('click', () => closeMenu(true));
    panel.addEventListener('close', () => button.setAttribute('aria-expanded', 'false'));
    $('alternatives-dialog').addEventListener('close', () => {
      context = null;
      window.AppPlayer.pause(true);
    });
    $('prepare-sensitivity').addEventListener('click', prepare);
    document.querySelectorAll('[data-profile]').forEach((button) => {
      button.querySelector('.profile-option-description').textContent = descriptions[button.dataset.profile];
      button.addEventListener('click', () => {
        if (!ready()) return;
        profile = button.dataset.profile;
        controls();
        refresh();
        persistSoon();
        closeMenu();
      });
    });
    $('compare-original').addEventListener('change', () => {
      compare = $('compare-original').checked;
      refresh();
      persistSoon();
    });
    $('listen-alternative').addEventListener('click', () => {
      if (!context) return;
      const event = context.event;
      const word = context.sentence.words?.find(
        (w) => event.anchor_seconds >= w.start && event.anchor_seconds <= w.end
      );
      window.AppPlayer.playSentence({ ...(word || context.sentence), id: null });
    });
  });
  return {
    open,
    ready,
    renderSentence,
    showOriginal: () => !ready() || (distinct() && compare),
    exportLines,
    save,
    isDirty: () => dirty,
    onRecord: null,
    selectedProfile: () => profile,
  };
})();
