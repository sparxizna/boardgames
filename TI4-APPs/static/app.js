(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const escape = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[c]);
  const colors = ['#5fe0c5', '#a88dfb', '#ffca78', '#e88799'];
  const roomMatch = location.pathname.match(/^\/r\/([A-Za-z0-9_-]+)$/);
  let roomId = roomMatch ? roomMatch[1] : null;
  let state = null;
  let selectedTile = null;
  let lastVersion = -1;
  let polling = false;

  function seatKey() { return `ti4-draft:seat:${roomId}`; }
  function adminKey() { return `ti4-draft:admin:${roomId}`; }
  function headerTokens() {
    const headers = {};
    if (roomId && localStorage.getItem(seatKey())) {
      headers['X-Seat-Token'] = localStorage.getItem(seatKey());
    }
    if (roomId && localStorage.getItem(adminKey())) {
      headers['X-Admin-Token'] = localStorage.getItem(adminKey());
    }
    return headers;
  }
  function showError(text) {
    $('errorBanner').textContent = text;
    $('errorBanner').hidden = false;
    $('connState').textContent = 'Sprawdź połączenie';
  }
  function clearError() { $('errorBanner').hidden = true; }
  async function api(endpoint, method = 'GET', body = null) {
    const headers = {...headerTokens()};
    if (body !== null) headers['Content-Type'] = 'application/json';
    const response = await fetch(endpoint, {
      method,
      headers,
      ...(body === null ? {} : {body: JSON.stringify(body)}),
      cache: 'no-store',
    });
    let data;
    try { data = await response.json(); } catch { data = {}; }
    if (!response.ok) {
      const message = typeof data.detail === 'string' ? data.detail : `Błąd serwera (${response.status})`;
      throw new Error(message);
    }
    return data;
  }
  async function act(endpoint, payload = null) {
    try {
      await api(`/api/rooms/${roomId}/${endpoint}`, 'POST', payload);
      clearError();
      await refresh(true);
    } catch (error) { showError(error.message); }
  }

  function seatsLabel(i) { return state.seats[i]?.name || `Gracz ${i+1}`; }
  function turnName() { return state.turn !== null ? seatsLabel(state.turn) : ''; }
  const homeIndices = [19, 24, 28, 33];
  function ring(radius) {
    const dirs = [[1,0],[1,-1],[0,-1],[-1,0],[-1,1],[0,1]];
    let q = -radius, r = radius, out = [];
    for (const [dq,dr] of dirs) {
      for (let k=0;k<radius;k++) { out.push({q,r,ring:radius}); q+=dq; r+=dr; }
    }
    return out;
  }
  const positions = [{q:0,r:0,ring:0}, ...ring(1), ...ring(2), ...ring(3)];

  function renderPlayers() {
    const me = state.my_seat;
    $('roleText').textContent = state.is_admin
      ? `Organizator${me !== null ? ` i gracz ${me+1}` : ''}`
      : (me !== null ? `Twoje miejsce: G${me+1}` : 'Obserwator - wybierz wolne miejsce');
    $('players').innerHTML = state.seats.map((s, i) => {
      const mine = me === i;
      const turn = state.stage === 'mapa' && state.turn === i;
      const status = s.claimed
        ? (s.choice ? `✓ ${escape(s.choice)}` : 'Czeka na wybór rasy')
        : 'Wolne miejsce';
      const buttons = [];
      if (!s.claimed && me === null && state.stage === 'rasy') {
        buttons.push(`<button data-claim="${i}" class="primary">Zarezerwuj</button>`);
      }
      if (state.is_admin && s.claimed && state.stage === 'rasy') {
        buttons.push(`<button data-release="${i}">Zwolnij</button>`);
      }
      return `<div class="player ${turn ? 'current' : ''} ${mine ? 'owned' : ''}">
        <div class="top">
          <span class="tag" style="background:${colors[i]}">G${i+1}</span>
          <b>${escape(s.name)}</b>
          ${mine ? '<span class="selected-label">TWOJE</span>' : ''}
        </div>
        <div class="choice">${status}</div>
        ${turn ? '<div class="public-choice statusok">Teraz układa heks</div>' : ''}
        ${buttons.length ? `<div class="seatbuttons">${buttons.join('')}</div>` : ''}
      </div>`;
    }).join('');
    $('players').querySelectorAll('[data-claim]').forEach((btn) => btn.onclick = async () => {
      const seat = Number(btn.dataset.claim);
      const name = $('myName').value.trim();
      if (!name) { showError('Najpierw wpisz swoje imię.'); $('myName').focus(); return; }
      try {
        const result = await api(`/api/rooms/${roomId}/claim`, 'POST', {seat, name});
        localStorage.setItem(seatKey(), result.seat_token);
        localStorage.setItem('ti4-draft:last-name', name);
        clearError();
        await refresh(true);
      } catch (error) { showError(error.message); }
    });
    $('players').querySelectorAll('[data-release]').forEach((btn) => btn.onclick = async () => {
      const i = Number(btn.dataset.release);
      if (!confirm(`Zwolnić miejsce gracza ${seatsLabel(i)}?`)) return;
      await act('release', {seat:i});
    });
    $('newDraft').hidden = !state.is_admin;
    $('startMap').hidden = !state.is_admin;
    const ready = state.stage === 'rasy' && state.seats.every((seat) => seat.claimed && seat.choice);
    $('startMap').disabled = !ready;
    $('startMap').textContent = state.stage === 'rasy' ? 'Przejdź do mapy' : 'Mapa rozpoczęta';
    $('startMap').hidden = !state.is_admin || state.stage !== 'rasy';
    $('myName').parentElement.hidden = state.my_seat !== null || state.stage !== 'rasy';
  }

  function renderRight() {
    const me = state.my_seat;
    const stage = state.stage;
    if (stage === 'rasy') {
      $('rightTitle').textContent = 'Wybór rasy';
      if (me === null) {
        $('rightBody').innerHTML = `<p class="headline">Zarezerwuj wolne miejsce po lewej.</p>
          <div class="note">Każdy gracz otrzymuje 3 różne losowe rasy. Przydział jest prywatny, więc inni nie mogą wybierać za Ciebie.</div>
          <p class="subheading">Wybrane rasy: ${state.seats.filter(s => s.choice).length}/4</p>`;
      } else {
        const options = state.my_options || [];
        $('rightBody').innerHTML = `<p class="headline">${escape(seatsLabel(me))}: wybierz 1 z 3 ras.</p>
          ${options.map((f) => `<button class="faction ${state.seats[me].choice === f ? 'selected' : ''}" data-faction="${escape(f)}">${escape(f)}<span class="small">${state.seats[me].choice === f ? 'Wybrana rasa' : 'Wybierz tę rasę'}</span></button>`).join('')}
          <div class="note">Wybór możesz zmienić do momentu rozpoczęcia układania mapy.</div>`;
        $('rightBody').querySelectorAll('[data-faction]').forEach((btn) => btn.onclick = () => act('faction', {faction:btn.dataset.faction}));
      }
      $('boardHint').textContent = `${state.seats.filter(s => s.choice).length}/4 graczy wybrało rasę. Po wyborach organizator uruchomi budowę galaktyki.`;
    } else if (stage === 'done') {
      $('rightTitle').textContent = 'Gotowa galaktyka';
      $('rightBody').innerHTML = `<div class="status"><div class="big">32 / 32</div><p>Wszyscy zakończyli rozmieszczanie heksów.</p></div><div class="note">Eksport JSON zawiera numery kafelków i współrzędne na mapie.</div>`;
      $('boardHint').textContent = 'Rozmieszczono 32/32 heksy. Pobierz wynik i odtwórz mapę przy stole.';
    } else {
      $('rightTitle').textContent = 'Wybór heksu';
      const turn = state.turn;
      const chosen = Object.values(state.placed).map(x => x.id);
      const myTurn = me !== null && me === turn;
      const hand = (state.my_hand || []).filter(t => !chosen.includes(t.id));
      if (!myTurn) {
        $('rightBody').innerHTML = `<div class="note">Ruch ${state.step+1}/32. Teraz wybiera <b style="color:${colors[turn]}">${escape(turnName())}</b>. Twój heks będzie można wybrać w Twojej turze.</div>
          ${me !== null ? `<p class="headline">Pozostało Ci ${state.remaining[me]} heksów.</p>` : '<p class="headline">Zajmowanie miejsc zostało zakończone.</p>'}`;
      } else {
        $('rightBody').innerHTML = `<p class="headline">Twój ruch ${state.step+1}/32. Wybierz 1 heks:</p>
          ${hand.map(t => `<div class="tile ${t.type === 'red' ? 'red' : ''} ${selectedTile === t.id ? 'selected' : ''}" data-tile="${t.id}"><div class="thumb">${t.id}</div><div><div class="name">${escape(t.name)}</div><div class="type">${t.type === 'blue' ? 'Niebieski' : 'Czerwony'} · kafelek przykładowy</div></div></div>`).join('')}
          <div class="note">Po wybraniu heksu kliknij wolne pole w aktywnym pierścieniu mapy.</div>`;
        $('rightBody').querySelectorAll('[data-tile]').forEach((btn) => btn.onclick = () => {
          selectedTile = Number(btn.dataset.tile);
          renderRight();
          drawBoard();
        });
      }
      const first = positions.find((p,k) => p.ring > 0 && !homeIndices.includes(k) && !state.placed[k]);
      $('boardHint').textContent = `Ruch ${state.step+1}/32 · ${turnName()} · aktywny pierścień: ${first?.ring ?? 3}`;
    }
    $('download').disabled = stage !== 'done';
  }

  function drawBoard() {
    const svg = $('board');
    svg.innerHTML = '';
    const size = 47, cx = 350, cy = 319;
    function point(q,r) { return {x: cx+Math.sqrt(3)*size*(q+r/2), y:cy+1.5*size*r}; }
    function polygon(x,y) {
      return Array.from({length:6}, (_,k) => {
        const a = (60*k-30) * Math.PI/180;
        return `${(x+size*.93*Math.cos(a)).toFixed(2)},${(y+size*.93*Math.sin(a)).toFixed(2)}`;
      }).join(' ');
    }
    const first = positions.find((p,k) => p.ring > 0 && !homeIndices.includes(k) && !state.placed[k]);
    positions.forEach((p,k) => {
      const pt = point(p.q,p.r);
      const group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      const home = homeIndices.includes(k), homeN = homeIndices.indexOf(k);
      const tile = state.placed[k];
      const cls = k===0 ? 'center' : home ? 'home' : tile ? tile.type : 'open';
      const available = state.stage === 'mapa' && first && p.ring === first.ring && !home && !tile;
      const actionable = available && state.turn === state.my_seat && state.my_seat !== null;
      group.setAttribute('class', `hex ${cls} ${available ? 'available' : ''} ${actionable ? 'actionable' : ''}`);
      const poly = document.createElementNS('http://www.w3.org/2000/svg','polygon');
      poly.setAttribute('points',polygon(pt.x,pt.y));
      poly.setAttribute('class','shape');
      group.appendChild(poly);
      function tx(content,y,css='') {
        const node = document.createElementNS('http://www.w3.org/2000/svg','text');
        node.setAttribute('x',pt.x);
        node.setAttribute('y',y);
        if (css) node.setAttribute('class',css);
        node.textContent = content;
        group.appendChild(node);
      }
      if (k===0) { tx('MECATOL',pt.y-5); tx('REX',pt.y+10); }
      else if (home) {
        tx('DOM',pt.y-8); tx(`G${homeN+1}`,pt.y+9);
        tx(state.seats[homeN]?.choice?.split(' ')[0]?.slice(0,10) || 'Macierzysty',pt.y+23,'minor');
      } else if (tile) { tx('#'+tile.id,pt.y-6); tx(tile.name.slice(0,13),pt.y+11,'minor'); }
      else { tx('○',pt.y-5,'muted'); tx(`P${p.ring} · ${k}`,pt.y+13,'minor'); }
      if (actionable) group.addEventListener('click', () => placeTile(k));
      svg.appendChild(group);
    });
    $('boardCount').textContent = `${state.step} / 32 heksów`;
    $('p1').className = 'stage-pill '+(state.stage === 'rasy'?'active':'done');
    $('p2').className = 'stage-pill '+(state.stage === 'mapa'?'active':state.stage === 'done'?'done':'');
    $('p3').className = 'stage-pill '+(state.stage === 'done'?'active':'');
  }

  function render() {
    if (!state) return;
    $('welcome').hidden = true;
    $('draftUI').hidden = false;
    $('roomLabel').textContent = state.id;
    $('invite').value = `${location.origin}/r/${state.id}`;
    $('connState').textContent = 'Synchronizacja online';
    renderPlayers();
    drawBoard();
    renderRight();
  }

  async function placeTile(index) {
    if (selectedTile === null) { showError('Najpierw wybierz heks po prawej.'); return; }
    try {
      await api(`/api/rooms/${roomId}/place`,'POST',{index,tile_id:selectedTile});
      selectedTile = null;
      clearError();
      await refresh(true);
    } catch(error) { showError(error.message); await refresh(true); }
  }
  async function refresh(force=false) {
    if (!roomId || polling) return;
    polling = true;
    try {
      const next = await api(`/api/rooms/${roomId}`);
      if (localStorage.getItem(seatKey()) && next.my_seat === null) localStorage.removeItem(seatKey());
      if (next.version !== lastVersion || force) {
        state = next;
        lastVersion = next.version;
        if (next.stage !== 'mapa' || next.turn !== next.my_seat) selectedTile = null;
        render();
      }
      clearError();
    } catch(error) { showError(error.message); }
    finally { polling = false; }
  }

  $('createRoom').onclick = async () => {
    $('createRoom').disabled = true;
    try {
      const r = await api('/api/rooms','POST');
      localStorage.setItem(`ti4-draft:admin:${r.room_id}`, r.admin_token);
      location.href = r.path;
    } catch (e) { showError(e.message); $('createRoom').disabled = false; }
  };
  $('copyLink').onclick = async () => {
    try { await navigator.clipboard.writeText($('invite').value); $('copyLink').textContent = 'Skopiowano'; }
    catch { $('invite').focus(); $('invite').select(); document.execCommand('copy'); $('copyLink').textContent = 'Skopiowano'; }
  };
  $('startMap').onclick = () => act('start');
  $('newDraft').onclick = () => { if(confirm('Wylosować nowe rasy i heksy? Miejsca graczy zostaną zachowane.')) act('reset'); };
  $('download').onclick = () => {
    if (state?.stage !== 'done') return;
    const payload = {
      type:'TI4_4P_NO_HYPERLANES_MULTIPLAYER_PROTOTYPE',
      players: state.seats.map((s,i)=>({name:s.name,faction:s.choice,homeIndex:homeIndices[i]})),
      speaker: state.seats[state.speaker].name,
      center:'Mecatol Rex',
      tiles: Object.entries(state.placed).map(([index,t]) => ({
        index:Number(index), ...positions[Number(index)], ...t,
      })),
      note: 'Przykładowe dane kafelków, niezweryfikowane pod kątem oficjalnej talii.',
    };
    const blob = new Blob([JSON.stringify(payload,null,2)],{type:'application/json'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `TI4_4_graczy_${state.id}.json`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href),1500);
  };
  $('myName').value = localStorage.getItem('ti4-draft:last-name') || '';
  if (roomId) { refresh(true); setInterval(()=>refresh(),1900); }
  else { $('connState').textContent = 'Nowy pokój'; }
})();
