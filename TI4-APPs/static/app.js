(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const escape = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[c]);
  const colors = ['#5fe0c5', '#a88dfb', '#ffca78', '#e88799', '#77b4ff', '#a9db75'];
  const roomMatch = location.pathname.match(/^\/r\/([A-Za-z0-9_-]+)$/);
  let roomId = roomMatch ? roomMatch[1] : null;
  let state = null;
  let selectedTile = null;
  let lastVersion = -1;
  let polling = false;
  let inspectedIndex = null;


  // Private history index: only its random browser key is stored locally.
  // The actual table state and bookmarks remain in PostgreSQL (SQLite for local runs).
  const LIBRARY_KEY = 'ti4-draft:table-library-v1';
  let savedTables = [];
  let historyBusy = false;
  function libraryToken() {
    let token = localStorage.getItem(LIBRARY_KEY);
    if (!/^[a-f0-9]{64}$/.test(token || '')) {
      token = Array.from(crypto.getRandomValues(new Uint8Array(32)), x => x.toString(16).padStart(2,'0')).join('');
      localStorage.setItem(LIBRARY_KEY, token);
    }
    return token;
  }
  async function libraryApi(endpoint, method='GET', body=null) {
    const headers = {'X-Library-Token': libraryToken()};
    if (body !== null) headers['Content-Type'] = 'application/json';
    const response = await fetch(endpoint, {method, headers, cache:'no-store', ...(body===null?{}:{body:JSON.stringify(body)})});
    let data;
    try { data=await response.json(); } catch { data={}; }
    if (!response.ok) {
      const error = new Error(typeof data.detail==='string'?data.detail:`Błąd serwera (${response.status})`);
      error.status=response.status;
      throw error;
    }
    return data;
  }
  function modeLabel(mode) { return mode==='free'?'Swobodny wybór ras':'Losowanie 3 ras'; }
  function layoutLabel(layout) {return ({standard:'Standardowa',hyperlanes:'Korytarze nadprzestrzenne',large:'Duża galaktyka'})[layout]||'Standardowa';}
  function totalTiles(){return state?.total_tiles ?? 32;}
  function playerCount(){return state?.player_count ?? state?.seats?.length ?? 4;}
  function ringNow(){return state?.active_ring ?? null;}
  function positionAt(index){return positions.find(p=>p.index===Number(index));}
  function stageLabel(stage) { return ({rasy:'Wybór ras',mapa:'Budowa galaktyki',done:'Gotowy stół'})[stage] || stage; }
  function renderTableHistory() {
    const list=$('savedTables');
    $('tablesCount').textContent=String(savedTables.length);
    $('saveTable').textContent=savedTables.some(t=>t.id===roomId)?'Zapisany stół · zmień nazwę':'Zapisz stół';
    if (!savedTables.length) {
      list.innerHTML='<div class="table-history-empty">Nie masz jeszcze zapisanych stołów. Utwórz nowy lub zapisz otwarty stół.</div>';
      return;
    }
    list.innerHTML=savedTables.map(t=>{
      const current=t.id===roomId;
      const date=new Date(t.saved_at*1000).toLocaleString('pl-PL',{dateStyle:'short',timeStyle:'short'});
      const seats=(t.seats||[]).filter(s=>s.claimed).map(s=>`<span><b>${escape(s.name)}</b>${s.choice?' · '+escape(s.choice):' · wybiera rasę'}</span>`).join('');
      return `<a class="saved-table ${current?'current-table':''}" href="/r/${encodeURIComponent(t.id)}">
        <div class="saved-table-top"><strong>${escape(t.label)}</strong><span class="saved-table-stage">${escape(stageLabel(t.stage))}</span></div>
        <div class="saved-table-meta"><span>${escape(modeLabel(t.faction_mode))}</span><span>${t.player_count||4} graczy · ${layoutLabel(t.board_layout)}</span><span>${Number(t.step)||0}/${t.total_tiles||32} heksy</span><span>${escape(date)}</span>${current?'<span class="current-table-label">Otwarty</span>':''}</div>
        <div class="saved-table-players">${seats||'<span>Brak zarezerwowanych miejsc</span>'}</div>
        <div class="saved-table-open">${current?'Otwórz ponownie':'Otwórz stół'} <span aria-hidden="true">→</span></div>
      </a>`;
    }).join('');
  }
  async function loadTableHistory(importLegacy=false) {
    if (historyBusy) return;
    historyBusy=true;
    $('refreshTables').disabled=true;
    $('tableHistoryMessage').textContent='Odczyt historii…';
    try {
      let result=await libraryApi('/api/table-history');
      savedTables=result.tables||[];
      if(importLegacy) {
        const known=new Set(savedTables.map(t=>t.id));
        const legacy=new Set();
        for(let i=0;i<localStorage.length;i++) {
          const key=localStorage.key(i)||'';
          const match=key.match(/^ti4-draft:(?:admin|seat):([A-Za-z0-9_-]+)$/);
          if(match && !known.has(match[1])) legacy.add(match[1]);
        }
        let imported=false, failed=false;
        for(const id of legacy) {
          try { await libraryApi('/api/rooms/'+encodeURIComponent(id)+'/save','POST',{}); imported=true; }
          catch(error) { if(error.status!==404) failed=true; }
        }
        if(imported) savedTables=(await libraryApi('/api/table-history')).tables||[];
        if(failed) $('tableHistoryMessage').textContent='Nie wszystkie starsze stoły udało się dodać. Odśwież historię.';
        else $('tableHistoryMessage').textContent='';
      } else $('tableHistoryMessage').textContent='';
      renderTableHistory();
    } catch(error) { $('tableHistoryMessage').textContent='Nie udało się odczytać historii: '+error.message; }
    finally { historyBusy=false; $('refreshTables').disabled=false; }
  }
  async function saveCurrentTable() {
    if(!state||!roomId)return;
    const existing=savedTables.find(t=>t.id===roomId);
    const label=window.prompt('Nazwa stołu w Twojej historii:',existing?.label||state.table_name||('Stół '+roomId));
    if(label===null)return;
    const button=$('saveTable');
    button.disabled=true;
    try {
      await libraryApi('/api/rooms/'+encodeURIComponent(roomId)+'/save','POST',{label:label.trim().slice(0,80)});
      $('tableHistoryMessage').textContent='Stół zapisany. Mapa, gracze i historia ruchów pozostają na serwerze.';
      // Load directly instead of racing a background history refresh.
      savedTables=(await libraryApi('/api/table-history')).tables||[];
      renderTableHistory();
      $('saveStatus').textContent='Zapisano w Moich stołach.';
    } catch(error) { showError(error.message); }
    finally {button.disabled=false;}
  }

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
  let homeIndices = [19, 24, 28, 33]; // dawne pokoje; nowe otrzymują układ z serwera
  function ring(radius) {
    const dirs = [[1,0],[1,-1],[0,-1],[-1,0],[-1,1],[0,1]];
    let q = -radius, r = radius, out = [];
    for (const [dq,dr] of dirs) {
      for (let k=0;k<radius;k++) { out.push({q,r,ring:radius}); q+=dq; r+=dr; }
    }
    return out;
  }
  let positions = [{q:0,r:0,ring:0}, ...ring(1), ...ring(2), ...ring(3)].map((p,index)=>({...p,index}));

  // Reference values for home systems and Mecatol; no changes to draft state or placement rules.
  const homeSystemData = [["Federacja Sol",1,[["Jord",4,2]]],["Koalicja Mentaków",2,[["Moll Primus",4,1]]],["Bractwo Yin",3,[["Darien",4,4]]],["Żagwie Muaat",4,[["Muaat",4,1]]],["Arborec",5,[["Nestphar",3,2]]],["L1Z1X",6,[["[0.0.0]",5,0]]],["Winnu",7,[["Winnu",3,4]]],["Nekrowirus",8,[["Mordai II",4,0]]],["Sojusz Naalu",9,[["Maaluuk",2,0],["Druaa",3,1]]],["Baronia Letnev",10,[["Arc Prime",4,0],["Wren Terra",2,1]]],["Klan Saar",11,[["Lisis II",1,0],["Ragh",2,1]]],["Uniwersytety Jol-Nar",12,[["Nar",2,3],["Jol",1,2]]],["Rój Sardakk N'orr",13,[["Tren'lak",1,0],["Quinarra",3,1]]],["Królestwo Xxcha",14,[["Archon Ren",2,3],["Archon Tau",1,1]]],["Plemiona Yssaril",15,[["Retillion",2,3],["Shalloq",1,2]]],["Emirat Hacan",16,[["Arretze",2,0],["Hercant",1,1],["Kamdorn",0,1]]],["Widma z Creussa",17,[]],["Geno-czarownicy Mahactów",52,[["Ixth",3,5]]],["Nomadzi",53,[["Arcturus",4,4]]],["Koteria Vuil’raith",54,[["Acheron",4,0]]],["Tytani Ul",55,[["Elysium",4,1]]],["Empirianie",56,[["The Dark",3,4]]],["Sojusz Naaz-Rokha",57,[["Naazir",2,1],["Rokha",1,2]]],["Konklawa Argentów",58,[["Valk",2,0],["Avar",1,1],["Ylir",0,2]]]];
  function makeReferenceSystem(id,rows,type="home"){
 const planets=rows.map(([name,resources,influence])=>({name,resources,influence,specialties:[],trait:"",legendary:false}));
 return {id,type,name:planets.map(p=>p.name).join(" / "),planets,resources:planets.reduce((n,p)=>n+p.resources,0),influence:planets.reduce((n,p)=>n+p.influence,0),wormholes:id===17?["delta"]:[],anomalies:id===56?["Mgławica"]:[],set:id>=51?"Proroctwo królów":"podstawka",legendary:false};
}

  function systemAt(index){
 if(index===0)return makeReferenceSystem(18,[["Mecatol Rex",1,6]],"center");
 const seat=homeIndices.indexOf(index);
 if(seat===-1)return state?.placed?.[index]||null;
 const faction=state?.seats?.[seat]?.choice;
 const entry=homeSystemData.find(([name])=>name===faction);
 if(!entry)return null;
 const [,id,rows]=entry;
 const system=makeReferenceSystem(id,rows);
 system.seatLabel=`G${seat+1} · ${seatsLabel(seat)} · ${faction}`;
 if(id===17){system.name="Brama Creuss";system.note="Układ macierzysty #51 (Creuss, Z 4 / W 2) leży poza galaktyką, połączony tunelem delta.";}
 return system;
}

  function attachArtImage(img,id,onSuccess,onFailure){
 let host=0,finished=false;
 function setSource(){const url=`${tileArtHosts[host]}ST_${id}.webp`;if(img.namespaceURI==="http://www.w3.org/2000/svg")img.setAttribute("href",url);else img.src=url;}
 img.addEventListener("load",()=>{if(!finished){finished=true;onSuccess?.();}});
 img.addEventListener("error",()=>{if(finished)return;if(++host<tileArtHosts.length)setSource();else{finished=true;onFailure?.();}});
 setSource();
}

  function addMapArtwork(group,poly,pt,size,index,tile){
 const ns="http://www.w3.org/2000/svg";
 const clip=document.createElementNS(ns,"clipPath");
 const clipId=`board-art-clip-${index}`;
 clip.setAttribute("id",clipId);
 clip.setAttribute("clipPathUnits","userSpaceOnUse");
 const boundary=document.createElementNS(ns,"polygon");
 boundary.setAttribute("points",poly.getAttribute("points"));
 clip.appendChild(boundary);group.appendChild(clip);
 const wrapper=document.createElementNS(ns,"g");
 wrapper.setAttribute("class","map-art");
 wrapper.setAttribute("clip-path",`url(#${clipId})`);
 const img=document.createElementNS(ns,"image");
 const radius=size*.93,height=Math.sqrt(3)*radius;
 for(const [key,value] of Object.entries({x:pt.x-radius,y:pt.y-height/2,width:2*radius,height,preserveAspectRatio:"xMidYMid meet",transform:`rotate(${tile.rotation ?? -30} ${pt.x} ${pt.y})`}))img.setAttribute(key,String(value));
 wrapper.appendChild(img);group.appendChild(wrapper);
 const outline=document.createElementNS(ns,"polygon");
 outline.setAttribute("class","shape art-outline");outline.setAttribute("points",poly.getAttribute("points"));group.appendChild(outline);
 const label=document.createElementNS(ns,"text");
 label.setAttribute("class","art-label");label.setAttribute("x",String(pt.x));label.setAttribute("y",String(pt.y-32));
 label.textContent=homeIndices.includes(index)?`G${homeIndices.indexOf(index)+1} · #${tile.id}${state.trade_goods?.[homeIndices.indexOf(index)]?` +${state.trade_goods[homeIndices.indexOf(index)]} TG`:``}`:`#${tile.id}`;group.appendChild(label);
 attachArtImage(img,tile.id,()=>group.classList.add("art-loaded"),()=>group.classList.remove("art-loaded"));
}

  // Artwork is an external reference, not copied into our repository or stored in Neon.
  const tilePreview = $('tilePreview');
  const tilePreviewImage = $('tilePreviewImage');
  const tilePreviewLoading = $('tilePreviewLoading');
  const tilePreviewUnavailable = $('tilePreviewUnavailable');
  const tilePreviewName = $('tilePreviewName');
  const tilePreviewSource = $('tilePreviewSource');
  const tilePreviewDetails = $('tilePreviewDetails');
  const tileArtHosts = [
    'https://raw.githubusercontent.com/KeeganW/ti4/66a152bc98d42fe8dc739107d2f0e96e361ea003/public/tiles/',
    'https://keeganw.github.io/ti4/tiles/',
  ];
  let tilePreviewId = null;
  let tilePreviewHost = 0;

  function moveTilePreview(e) {
    if (tilePreview.hidden || !e || !Number.isFinite(e.clientX)) return;
    const w = tilePreview.offsetWidth || 296;
    const h = tilePreview.offsetHeight || 390;
    const margin = 10;
    let x = e.clientX + 20;
    let y = e.clientY + 18;
    if (x + w + margin > window.innerWidth) x = e.clientX - w - 20;
    if (y + h + margin > window.innerHeight) y = e.clientY - h - 18;
    tilePreview.style.left = `${Math.max(margin, Math.min(x, window.innerWidth - w - margin))}px`;
    tilePreview.style.top = `${Math.max(margin, Math.min(y, window.innerHeight - h - margin))}px`;
  }

  function showTilePreview(tile, e) {
    if (!tile || !Number.isInteger(Number(tile.id))) return;
    const tileId = Number(tile.id);
    if (tilePreviewId !== tileId) {
      tilePreviewId = tileId;
      tilePreviewHost = 0;
      tilePreviewName.textContent = `Heks #${tileId} · ${tile.name || ''}${tile.seatLabel ? ' · '+tile.seatLabel : ''}`;
      tilePreviewDetails.innerHTML = tileDetailsHTML(tile,true,true);
      tilePreviewSource.textContent = 'Grafika: FFG / Asmodee · katalog KeeganW/ti4';
      tilePreviewImage.alt = `Prawdziwy kafelek #${tileId}: ${tile.name || ''}`;
      tilePreviewImage.hidden = true;
      tilePreviewLoading.hidden = false;
      tilePreviewUnavailable.hidden = true;
      tilePreviewImage.onload = () => {
        if (tilePreviewId !== tileId) return;
        tilePreviewImage.hidden = false;
        tilePreviewLoading.hidden = true;
        tilePreviewUnavailable.hidden = true;
      };
      tilePreviewImage.onerror = () => {
        if (tilePreviewId !== tileId) return;
        if (tilePreviewHost + 1 < tileArtHosts.length) {
          tilePreviewHost += 1;
          tilePreviewImage.src = `${tileArtHosts[tilePreviewHost]}ST_${tileId}.webp`;
          return;
        }
        tilePreviewImage.hidden = true;
        tilePreviewLoading.hidden = true;
        tilePreviewUnavailable.hidden = false;
      };
      tilePreviewImage.src = `${tileArtHosts[0]}ST_${tileId}.webp`;
    }
    tilePreview.hidden = false;
    tilePreview.setAttribute('aria-hidden', 'false');
    moveTilePreview(e);
  }

  function hideTilePreview() {
    tilePreview.hidden = true;
    tilePreview.setAttribute('aria-hidden', 'true');
  }

  // Authentic Polish legendary-planet ability cards pictured in the user's
  // Prophecy of Kings Polish rulebook, pages 7 and 10; cropped without redrawing.
  const legendaryCardData = {
    'Imperialny magazyn broni': {
      planet: 'Kres Nadziei',
      file: '/static/cards/imperialny-magazyn-broni.webp',
      source: 'Proroctwo królów - instrukcja PL, str. 7',
      text: 'Na końcu swojej tury możesz wyczerpać tę kartę, aby umieścić 1 mecha ze swojej puli posiłków na dowolnej kontrolowanej przez ciebie planecie albo dobrać 1 kartę akcji.',
      mapLabel: '★ Magazyn broni',
    },
    'Atramentowi': {
      planet: 'Primor',
      file: '/static/cards/atramentowi.webp',
      source: 'Proroctwo królów - instrukcja PL, str. 10',
      text: 'Na końcu swojej tury możesz wyczerpać tę kartę, aby umieścić do 2 jednostek piechoty ze swojej puli posiłków na jednej kontrolowanej przez ciebie planecie.',
      mapLabel: '★ Atramentowi',
    },
  };
  const abilityPreview = $('abilityPreview');
  const abilityPreviewImg = $('abilityPreviewImg');
  const abilityPreviewHeading = $('abilityPreviewHeading');
  const abilityPreviewDescription = $('abilityPreviewDescription');
  const abilityPreviewSource = $('abilityPreviewSource');
  const abilityPreviewMissing = $('abilityPreviewMissing');
  let activeAbility = null;

  function moveAbilityPreview(e) {
    if (abilityPreview.hidden || !e || !Number.isFinite(e.clientX)) return;
    const w = abilityPreview.offsetWidth || 448;
    const h = abilityPreview.offsetHeight || 390;
    const m = 10;
    const x = e.clientX + w + 22 > window.innerWidth ? e.clientX - w - 20 : e.clientX + 20;
    const y = e.clientY + h + 18 > window.innerHeight ? e.clientY - h - 18 : e.clientY + 18;
    abilityPreview.style.left = `${Math.max(m, Math.min(x, window.innerWidth - w - m))}px`;
    abilityPreview.style.top = `${Math.max(m, Math.min(y, window.innerHeight - h - m))}px`;
  }

  function showAbilityPreview(name, e) {
    const ability = legendaryCardData[name];
    if (!ability) return;
    hideTilePreview();
    if (activeAbility !== name) {
      activeAbility = name;
      abilityPreviewHeading.textContent = `${name} - ${ability.planet}`;
      abilityPreviewDescription.textContent = ability.text;
      abilityPreviewSource.textContent = ability.source + ' · zdjęcie oryginalnej karty z instrukcji';
      abilityPreviewMissing.hidden = true;
      abilityPreviewImg.hidden = false;
      abilityPreviewImg.alt = `Oryginalna polska karta zdolności ${name}`;
      abilityPreviewImg.onerror = () => {
        if (activeAbility !== name) return;
        abilityPreviewImg.hidden = true;
        abilityPreviewMissing.hidden = false;
      };
      abilityPreviewImg.src = ability.file;
    }
    abilityPreview.hidden = false;
    abilityPreview.setAttribute('aria-hidden', 'false');
    moveAbilityPreview(e);
  }

  function hideAbilityPreview() {
    abilityPreview.hidden = true;
    abilityPreview.setAttribute('aria-hidden', 'true');
  }

  const techLabels = {
    'biotyka': 'Biotyka',
    'cybernetyka': 'Cybernetyka',
    'napędy': 'Napędy',
    'wojna': 'Wojna',
  };
  function planetRowHTML(planet, inlineCard=false) {
    const badges = (planet.specialties || []).map((s) =>
      `<span class="tech tech-${escape(s)}" title="Specjalizacja technologiczna: ${escape(s)}">✦ ${escape(techLabels[s] || s)}</span>`).join('');
    const ability = planet.legendary ? legendaryCardData[planet.legendary_ability] : null;
    const legendary = planet.legendary ? '<span class="legendary">★ Legendarna</span>' : '';
    const abilityInfo = ability && inlineCard ? `<div class="legendary-ability inline-card"><b>${escape(planet.legendary_ability)}</b><p class="legendary-ability-description">${escape(ability.text)}</p><img class="inline-ability-art" src="${escape(ability.file)}" alt="Oryginalna karta: ${escape(planet.legendary_ability)}" decoding="async" onerror="this.hidden=true"><span class="tile-origin">${escape(ability.source)}</span></div>` : ability ? `<div class="legendary-ability">
      <div class="legendary-ability-heading">Zdolność legendarnej planety:
        <button type="button" class="legendary-ability-name" data-legendary-card="${escape(planet.legendary_ability)}"
          aria-label="Pokaż oryginalną kartę zdolności ${escape(planet.legendary_ability)}"
        >${escape(planet.legendary_ability)} <span aria-hidden="true">◈</span></button>
      </div>
      <p class="legendary-ability-description">${escape(ability.text)}</p>
      <span class="legendary-ability-hint">Najedź na nazwę zdolności, aby zobaczyć oryginalną polską kartę.</span>
    </div>` : '';
    return `<div class="planet-row">
      <div class="planet-top"><b>${escape(planet.name)}</b><span class="planet-values"><span title="Zasoby">Z ${planet.resources}</span><span title="Wpływy">W ${planet.influence}</span></span></div>
      <div class="planet-bottom"><span class="trait">${planet.trait ? `Cecha: ${escape(planet.trait)}` : 'Bez cechy'}</span>${badges}${legendary}</div>
      ${abilityInfo}
    </div>`;
  }
  function tileDetailsHTML(t, condensed=false, inlineCard=false) {
    const planets = (t.planets || []).length
      ? t.planets.map(p=>planetRowHTML(p,inlineCard)).join('')
      : '<div class="planet-empty">Brak planet</div>';
    const tags = [
      ...(t.wormholes || []).map(w => `<span class="feature wormhole">Tunel ${escape(w)}</span>`),
      ...(t.anomalies || []).map(a => `<span class="feature anomaly">${escape(a)}</span>`),
    ].join('');
    return `<div class="tile-data ${condensed?'condensed':''}">
      <div class="tile-metrics"><span><b>Z ${t.resources ?? 0}</b> <small>Zasoby</small></span><span><b>W ${t.influence ?? 0}</b> <small>Wpływy</small></span></div>
      ${planets}
      ${tags ? `<div class="tile-tags">${tags}</div>` : ''}
      ${t.note ? `<div class="note">${escape(t.note)}</div>` : ''}
       <div class="tile-origin">${escape(t.set || '')}</div>
    </div>`;
  }
  function tileCardHTML(t, canSelect=false) {
    const selected = selectedTile === t.id;
    return `<div class="tile ${t.type === 'red' ? 'red' : ''} ${selected ? 'selected' : ''} ${canSelect ? 'selectable' : 'readonly'}" data-preview-tile="${t.id}" ${canSelect ? `data-tile="${t.id}" role="button" tabindex="0" aria-pressed="${selected}"` : ''}>
      <div class="tile-heading"><span class="thumb">${t.id}</span><span class="tile-title"><b>${escape(t.name)}</b><small>${t.type === 'blue' ? 'Niebieski' : 'Czerwony'} · kafelek nr ${t.id}</small></span>${selected ? '<span class="selected-label">WYBRANY</span>' : ''}</div>
      ${tileDetailsHTML(t,true)}
      <a class="original-tile-link" href="https://ti4rules.com/compendium/systems/${t.id}/"
         target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()"
         title="Otwórz zewnętrzną stronę z autentyczną grafiką kafelka">Zobacz prawdziwy heks nr ${t.id} ↗</a>
    </div>`;
  }
  function tileTooltip(t) {
    const planetLines=(t.planets||[]).map(p=>{
      const spec=(p.specialties||[]).length ? ` · specjalizacja: ${p.specialties.join(', ')}`:'';
      return `${p.name}: zasoby ${p.resources}, wpływy ${p.influence}${spec}${p.legendary?' · legendarna':''}`;
    });
    return [`Heks ${t.id}: ${t.name}`, ...planetLines, ...(t.anomalies||[]), ...(t.wormholes||[]).map(w=>'Tunel: '+w)].join('\n');
  }
  function renderHexDetails(){
 const el=$("hexDetails"),tile=inspectedIndex===null?null:systemAt(inspectedIndex);
 if(!tile){el.hidden=true;el.innerHTML="";return;}
 el.hidden=false;
 el.innerHTML=`<div class="inspection-heading"><b>Heks nr ${tile.id}: ${escape(tile.name)}${tile.seatLabel?' · '+escape(tile.seatLabel):''}</b><button type="button" id="closeHexDetails" aria-label="Zamknij szczegóły">Zamknij</button></div><div class="inspection-layout"><div><img id="inspectionImage" class="inspection-image" alt="Oryginalny heks nr ${tile.id}" decoding="async" hidden><div id="inspectionImageUnavailable" class="tile-origin" hidden>Grafika chwilowo niedostępna.</div></div>${tileDetailsHTML(tile,false,true)}</div><p><a class="original-tile-link" href="https://ti4rules.com/compendium/systems/${tile.id}/" target="_blank" rel="noopener noreferrer">Zobacz autentyczny heks ${tile.id} ↗</a></p>`;
 const img=$("inspectionImage"),missing=$("inspectionImageUnavailable");
 attachArtImage(img,tile.id,()=>{img.hidden=false;},()=>{missing.hidden=false;});
 $("closeHexDetails").onclick=()=>{inspectedIndex=null;drawBoard();};
}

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
      const left = state.remaining_by_color?.[i];
      const remainingBadges = state.stage !== 'rasy' && left
        ? `<span class="player-remaining" title="Pozostałe heksy gracza - tylko liczba, bez numerów kafelków">
            <span class="remaining-pill blue" aria-label="Niebieskich heksów pozostało: ${left.blue}" title="Pozostało ${left.blue} niebieskich heksów"><i></i>${left.blue}</span>
            <span class="remaining-pill red" aria-label="Czerwonych heksów pozostało: ${left.red}" title="Pozostało ${left.red} czerwonych heksów"><i></i>${left.red}</span>
          </span>`
        : '';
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
          <b class="player-name">${escape(s.name)}</b>
          ${remainingBadges}
          ${state.speaker===i ? '<span class="speaker-tag" title="Speaker">SPEAKER</span>' : ''}
          ${state.trade_goods?.[i] ? `<span class="tg-tag" title="Rekompensata startowa (po zbudowaniu mapy)">+${state.trade_goods[i]} TG</span>` : ''}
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
        void loadTableHistory(true);
      } catch (error) { showError(error.message); }
    });
    $('players').querySelectorAll('[data-release]').forEach((btn) => btn.onclick = async () => {
      const i = Number(btn.dataset.release);
      if (!confirm(`Zwolnić miejsce gracza ${seatsLabel(i)}?`)) return;
      await act('release', {seat:i});
    });
    $('startMap').hidden = !state.is_admin;
    const ready = state.stage === 'rasy' && state.seats.every((seat) => seat.claimed && seat.choice);
    $('startMap').disabled = !ready;
    $('startMap').textContent = state.stage === 'rasy' ? 'Przejdź do mapy' : 'Mapa rozpoczęta';
    $('startMap').hidden = !state.is_admin || state.stage !== 'rasy';
    $('myName').parentElement.hidden = state.my_seat !== null || state.stage !== 'rasy';
  }

  function renderRight() {
    hideTilePreview();
    hideAbilityPreview();
    const me = state.my_seat;
    const stage = state.stage;
    if (stage === 'rasy') {
      $('rightTitle').textContent = 'Wybór rasy';
      if (me === null) {
        $('rightBody').innerHTML = `<p class="headline">Zarezerwuj wolne miejsce po lewej.</p>
          <div class="note">${state.faction_mode==='free'?'Każdy gracz wybiera dowolną wolną rasę z podstawki i Proroctwa królów.':'Każdy gracz otrzymuje 3 różne losowe rasy. Przydział jest prywatny, więc inni nie mogą wybierać za Ciebie.'}</div>
          <p class="subheading">Wybrane rasy: ${state.seats.filter(s => s.choice).length}/${playerCount()}</p>`;
      } else {
        const options = state.my_options || [];
        $('rightBody').innerHTML = `<p class="headline">${escape(seatsLabel(me))}: ${state.faction_mode==='free'?'wybierz dowolną wolną rasę.':'wybierz 1 z 3 ras.'}</p>
          ${options.map((f) => `<button class="faction ${state.seats[me].choice === f ? 'selected' : ''}" data-faction="${escape(f)}">${escape(f)}<span class="small">${state.seats[me].choice === f ? 'Wybrana rasa' : 'Wybierz tę rasę'}</span></button>`).join('')}
          <div class="note">${state.faction_mode==='free'?'Rasy zajęte przez innych graczy znikają z listy. ':''}Wybór możesz zmienić do momentu rozpoczęcia układania mapy.</div>`;
        $('rightBody').querySelectorAll('[data-faction]').forEach((btn) => btn.onclick = () => act('faction', {faction:btn.dataset.faction}));
      }
      $('boardHint').textContent = `${state.seats.filter(s => s.choice).length}/${playerCount()} graczy wybrało rasę. Po wyborach organizator uruchomi budowę galaktyki.`;
    } else if (stage === 'done') {
      $('rightTitle').textContent = 'Gotowa galaktyka';
      $('rightBody').innerHTML = `<div class="status"><div class="big">${totalTiles()} / ${totalTiles()}</div><p>Wszyscy zakończyli rozmieszczanie heksów.</p></div><div class="note">Kliknij heks na mapie, aby sprawdzić planety, zasoby, wpływy, specjalizacje technologiczne i anomalie. Eksport JSON zawiera również te informacje.</div>`;
      $('boardHint').textContent = `Rozmieszczono ${totalTiles()}/${totalTiles()} heksy. Najedź na heks, aby zobaczyć oryginalną grafikę i parametry, lub kliknij, aby otworzyć szczegóły.`;
    } else {
      $('rightTitle').textContent = 'Twój zestaw heksów';
      const turn = state.turn;
      const chosen = Object.values(state.placed).map(x => x.id);
      const myTurn = me !== null && me === turn;
      const hand = (state.my_hand || []).filter(t => !chosen.includes(t.id));
      const availableHand = state.extra_pending && myTurn ? hand.filter(t=>t.id===state.extra_tile?.id) : hand;
      let message = myTurn
        ? `<p class="headline">Twój ruch ${state.step+1}/${totalTiles()} - wybierz heks i pole na planszy.</p>`
        : `<div class="note">Ruch ${state.step+1}/${totalTiles()}. Teraz wybiera <b style="color:${colors[turn]}">${escape(turnName())}</b>. Możesz przejrzeć własne heksy.</div>`;
      if(state.extra_pending) message+=`<div class="note setup-extra"><b>Dodatkowy czerwony heks #${state.extra_tile?.id}</b> - najpierw Speaker (${escape(seatsLabel(state.speaker))}) umieszcza go obok Mecatol Rex. Nie jest częścią jego zwykłej ręki.</div>`;
      if (me === null) message += '<p class="headline">Rezerwacje zostały zakończone. Możesz oglądać gotowe heksy na mapie.</p>';
      else message += `<div class="hand-count">Pozostało Ci <b>${state.remaining[me]}</b> heksów (${state.remaining_by_color[me].blue} niebieskich / ${state.remaining_by_color[me].red} czerwonych)</div>`;
      const targets = state.legal_targets || {};
      const availableForSelected = selectedTile !== null ? (targets[String(selectedTile)] || []) : [];
      if (myTurn && state.forced_placement) {
        message += '<div class="note">Wyjątek z instrukcji: nie ma żadnego ruchu bez naruszenia zasad sąsiedztwa. Możesz dołożyć heks mimo sąsiedztwa anomalii lub identycznych tuneli.</div>';
      }
      if (myTurn && selectedTile !== null && availableForSelected.length === 0) {
        message += '<div class="note rules-warning">Wybrany heks nie ma dozwolonego pola. Wybierz inny heks - zasady nie pozwalają tu sąsiadować anomaliom ani tunelom tego samego typu.</div>';
      }
      $('rightBody').innerHTML = message + availableHand.map(t=>tileCardHTML(t,myTurn)).join('') + (myTurn ? '<div class="note">Wybierz heks. Na mapie podświetlą się tylko dozwolone pola. Sąsiednie anomalie i tunele tego samego typu są blokowane, o ile istnieje inny ruch.</div>':'');
      $('rightBody').querySelectorAll('[data-tile]').forEach((btn) => {
        function selectThis() {selectedTile=Number(btn.dataset.tile);renderRight();drawBoard();}
        btn.onclick=selectThis;
        btn.onkeydown=(e)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();selectThis();}};
      });
      $('boardHint').textContent = `Ruch ${state.step+1}/${totalTiles()} · ${turnName()} · aktywny pierścień: ${ringNow() ?? '-'}. Najedź na położony heks, aby zobaczyć grafikę i parametry; kliknij, aby otworzyć szczegóły.`;
    }
    $('download').disabled = stage !== 'done';
  }

  function drawBoard() {
    hideTilePreview();
    hideAbilityPreview();
    const svg = $('board');
    svg.innerHTML = '';
    const size = state.board_layout==='large' ? 35 : 47, cx = 350, cy = 319;
    function point(q,r) { return {x: cx+Math.sqrt(3)*size*(q+r/2), y:cy+1.5*size*r}; }
    function polygon(x,y) {
      return Array.from({length:6}, (_,k) => {
        const a = (60*k-30) * Math.PI/180;
        return `${(x+size*.93*Math.cos(a)).toFixed(2)},${(y+size*.93*Math.sin(a)).toFixed(2)}`;
      }).join(' ');
    }
    const firstRing=ringNow();
    positions.forEach(p => {
      const k=p.index;
      const lane=state.fixed_hyperlanes?.[k];
      const pt = point(p.q,p.r);
      const group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      const home = homeIndices.includes(k), homeN = homeIndices.indexOf(k);
      const tile = state.placed[k];
      const displayTile = systemAt(k);
      const cls = k===0 ? 'center' : home ? 'home' : lane ? 'hyperlane' : tile ? tile.type : 'open';
      const available = state.stage === 'mapa' && k!==0 && p.ring === firstRing && !home && !lane && !tile;
      const myTurn = state.turn === state.my_seat && state.my_seat !== null;
      const legalForTile = selectedTile !== null && (state.legal_targets?.[String(selectedTile)] || []).includes(k);
      const actionable = available && myTurn && legalForTile;
      const blocked = available && myTurn && selectedTile !== null && !legalForTile;
      group.setAttribute('class', `hex ${cls} ${available ? 'available' : ''} ${actionable ? 'actionable' : ''} ${blocked ? 'blocked-target' : ''}`);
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
        return node;
      }
      if (k===0) { tx('MECATOL',pt.y-5); tx('REX',pt.y+10); }
      else if (home) {
        const faction = state.seats[homeN]?.choice || '';
        if (faction === 'Widma z Creussa') {
          tx('BRAMA CREUSS',pt.y-8);
          tx('#17 · G'+(homeN+1),pt.y+9);
          tx('Dom #51 poza mapą',pt.y+23,'minor');
          const tip=document.createElementNS('http://www.w3.org/2000/svg','title');
          tip.textContent='Widma z Creussa: Brama Creuss (#17) w miejscu startowym; układ macierzysty (#51) poza mapą, połączony tunelem delta.';
          group.appendChild(tip);
        } else {
          tx('DOM',pt.y-8); tx(`G${homeN+1}`,pt.y+9);
          tx(faction.split(' ')[0]?.slice(0,10) || 'Macierzysty',pt.y+23,'minor');
        }
      } else if (lane) {
        tx(lane.id,pt.y-5);tx('Korytarz',pt.y+10,'minor');
        addMapArtwork(group,poly,pt,size,k,{id:lane.id,rotation:lane.rotation});
        const tip=document.createElementNS('http://www.w3.org/2000/svg','title');
        tip.textContent=`Korytarz ${lane.id} - stały element mapy, nie jest systemem. Nie można umieścić tu heksu ani żetonu pogranicza.`;
        group.appendChild(tip);
      } else if (tile) {
        tx('#'+tile.id,pt.y-23);
        const label=(tile.planets||[]).map(p=>p.name);
        if (label.length === 0) {
          tx((tile.anomalies||[]).length ? (tile.anomalies[0].length>17?'Anomalia':tile.anomalies[0]) : 'Pusty układ',pt.y-3,'minor');
        } else if (label.length === 1 && (tile.anomalies || []).length) {
          // PoK #67 Cormund (szczelina) i #68 Everra (mgławica):
          // pokaż jednocześnie planetę i anomalię, bez zmieniania danych heksu.
          const anomalyNames = { 'Szczelina grawitacyjna': 'Szczelina graw.' };
          tx(label[0].slice(0,15),pt.y-9,'minor');
          tx((anomalyNames[tile.anomalies[0]] || tile.anomalies[0]).slice(0,18),pt.y+4,'anomaly-label');
        } else if (label.length === 1) {
          tx(label[0].slice(0,15),pt.y-5,'minor');
        } else {
          tx(label[0].slice(0,12),pt.y-8,'minor');
          tx((label.length === 2 ? label[1] : label[1]+' +'+(label.length-2)).slice(0,16),pt.y+3,'minor');
        }
        tx(`Z ${tile.resources ?? 0}  /  W ${tile.influence ?? 0}`,pt.y+18,'metric');
        const special=(tile.planets||[]).flatMap(p=>p.specialties||[]);
        const notes=[...(tile.wormholes||[]).map(w=>w==='alfa'?'α':w==='beta'?'β':'γ'),...(special.length?['✦ '+special.join(', ')] : []), ...(tile.legendary?['★']:[])];
        const legendaryPlanet = (tile.planets || []).find(p => p.legendary_ability && legendaryCardData[p.legendary_ability]);
        if (legendaryPlanet) {
          const label = tx(legendaryCardData[legendaryPlanet.legendary_ability].mapLabel,pt.y+29,'legendary-map-label');
          label.setAttribute('data-legendary-card', legendaryPlanet.legendary_ability);
          label.setAttribute('tabindex','0');
          label.setAttribute('role','button');
          label.setAttribute('aria-label','Pokaż kartę zdolności '+legendaryPlanet.legendary_ability);
        } else if (notes.length) tx(notes.join(' ').slice(0,22),pt.y+29,'tech-symbol');
        const tip=document.createElementNS('http://www.w3.org/2000/svg','title');
        tip.textContent=tileTooltip(tile);
        group.appendChild(tip);
      }
      else { tx('○',pt.y-5,'muted'); tx(`P${p.ring} · ${k}`,pt.y+13,'minor'); }
      if (displayTile) {
        addMapArtwork(group,poly,pt,size,k,displayTile);
        group.classList.add('inspectable');
        group.setAttribute('tabindex','0');
        group.setAttribute('role','button');
        group.setAttribute('aria-label',tileTooltip(displayTile)+(displayTile.seatLabel?' · '+displayTile.seatLabel:''));
        const nativeTitle=group.querySelector('title');
        if(nativeTitle)nativeTitle.remove();
        group.addEventListener('pointerenter',e=>{if(e.pointerType!=='touch')showTilePreview(displayTile,e);});
        group.addEventListener('pointermove',e=>{if(e.pointerType!=='touch')moveTilePreview(e);});
        group.addEventListener('pointerleave',hideTilePreview);
        group.addEventListener('focus',()=>{const r=group.getBoundingClientRect();showTilePreview(displayTile,{clientX:r.right,clientY:r.top});});
        group.addEventListener('blur',hideTilePreview);
        if(inspectedIndex===k)group.classList.add('inspected');
        const inspect=()=>{inspectedIndex=k;drawBoard();};
        group.addEventListener('click',inspect);
        group.addEventListener('keydown',e=>{if(e.target===group&&(e.key==='Enter'||e.key===' ')){e.preventDefault();inspect();}});
      } else if (actionable) group.addEventListener('click', () => placeTile(k));
      else if (blocked) group.addEventListener('click', () => showError('To pole jest niedozwolone dla wybranego heksu. Sprawdź sąsiednie anomalie i tunele lub wybierz inny heks.'));
      svg.appendChild(group);
    });
    $('boardCount').textContent = `${state.step} / ${totalTiles()} heksów`;
    renderHexDetails();
    $('p1').className = 'stage-pill '+(state.stage === 'rasy'?'active':'done');
    $('p2').className = 'stage-pill '+(state.stage === 'mapa'?'active':state.stage === 'done'?'done':'');
    $('p3').className = 'stage-pill '+(state.stage === 'done'?'active':'');
  }

  let historyFilter = 'all';

  function renderPlacementHistory() {
    const panel = $('placementHistory');
    const history = state?.placement_history || [];
    panel.hidden = state.stage === 'rasy' && history.length === 0;
    if (panel.hidden) return;
    $('historyCount').textContent = `${history.length} / ${totalTiles()} ruchów`;

    const filter = $('historyFilter');
    filter.innerHTML = '<option value="all">Wszyscy gracze</option>'
      + state.seats.map((s, i) => `<option value="${i}">G${i + 1} · ${escape(s.name)} (${history.filter(e => e.seat === i).length})</option>`).join('');
    filter.value = historyFilter;
    if (filter.value !== historyFilter) { historyFilter = 'all'; filter.value = 'all'; }

    const visible = history.filter(e => historyFilter === 'all' || String(e.seat) === historyFilter).slice().reverse();
    if (visible.length === 0) {
      $('historyEntries').innerHTML = '<p class="placement-empty">Ten gracz nie położył jeszcze żadnego heksu.</p>';
      return;
    }

    // One concise line per move; eight-move cycles are draft series, not game rounds.
    const series = [];
    for (const move of visible) {
      const cycle = move.extra ? 0 : Math.floor((move.move - 1 - (state.extra_red_count||0)) / (2*playerCount())) + 1;
      if (!series.length || series[series.length - 1].cycle !== cycle) {
        series.push({ cycle, moves: [] });
      }
      series[series.length - 1].moves.push(move);
    }

    $('historyEntries').innerHTML = series.map(group => {
      const start = group.cycle===0?1:(group.cycle-1)*2*playerCount()+1+(state.extra_red_count||0);
      const end = group.cycle===0?1:Math.min(totalTiles(),group.cycle*2*playerCount()+(state.extra_red_count||0));
      const rows = group.moves.map(e => {
        const tile = state.placed[e.index] || {};
        const notes = [...(e.anomalies || []), ...(e.wormholes || []).map(w => `Tunel ${w}`)].join(' · ');
        return `<button type="button" class="placement-entry ${e.tile_type === 'red' ? 'is-red' : 'is-blue'}" data-history-index="${e.index}" style="--seat-accent:${colors[e.seat]}" aria-label="Ruch ${e.move}: ${escape(e.player)} ułożył heks ${e.tile_id}, ${escape(e.tile_name)}, na pierścieniu ${e.ring}, pole ${e.index}. Pokaż na mapie.">
          <span class="history-sequence">${String(e.move).padStart(2, '0')}</span>
          <span class="history-player"><span class="history-seat">G${e.seat + 1}</span><b class="history-player-name">${escape(e.player)}</b></span>
          <span class="history-tile">
            <span class="history-tile-color" aria-label="${e.tile_type === 'red' ? 'Czerwony' : 'Niebieski'} heks"></span>
            <strong>#${e.tile_id}</strong>
            <span class="history-tile-name">${escape(e.tile_name)}</span>
            ${notes ? `<span class="history-tile-notes">${escape(notes)}</span>` : ''}
          </span>
          <span class="history-values" title="Suma zasobów i wpływów planet w heksie">Z ${tile.resources ?? 0}<span class="history-values-split">/</span> W ${tile.influence ?? 0}</span>
          <span class="history-location">P${e.ring} <span>·</span> pole ${e.index}</span>
          <span class="history-jump" aria-hidden="true">⌖</span>
        </button>`;
      }).join('');
      return `<section class="history-series" aria-label="Seria draftu ${group.cycle}">
        <div class="history-series-heading">
          <span class="history-series-no">${group.cycle===0?'Dodatkowy heks Speakera':`Seria ${group.cycle}`}</span>
          <span class="history-series-range">Ruchy ${start}–${end}</span>
          <span class="history-series-count">${group.moves.length} ${group.moves.length === 1 ? 'ruch' : 'ruchów'}${historyFilter === 'all' ? '' : ' tego gracza'}</span>
        </div>
        <div class="history-series-rows">${rows}</div>
      </section>`;
    }).join('');
  }


  function renderSetupChecklist(){
    const el=$('setupChecklist');
    el.hidden=state.stage!=='done';
    if(el.hidden)return;
    const compensation=state.seats.map((s,i)=>state.trade_goods?.[i]?'<li>'+escape(s.name)+' (G'+(i+1)+') otrzymuje '+state.trade_goods[i]+' TG.</li>':'').filter(Boolean).join('');
    const frontier=Object.entries(state.placed).filter(([,t])=>!t.planets?.length).map(([,t])=>'#'+t.id);
    if(state.seats.some(s=>s.choice==='Widma z Creussa'))frontier.push('#17 Brama Creuss');
    const creuss=state.seats.some(s=>s.choice==='Widma z Creussa');
    const empyrean=state.seats.some(s=>s.choice==='Empirianie');
    el.innerHTML=`<h2>Przygotowanie fizycznego stołu · TI4 + Proroctwo królów</h2>
      <p class="note">LRR 2.0, Complete Setup, str. 4–6 oraz 38.1 (str. 18–19), 44 (str. 20), 100 (str. 37).</p>
      <ol class="setup-steps">
      <li><b>Speaker i frakcje:</b> Speaker - ${escape(seatsLabel(state.speaker))}. Każdy bierze komponenty swojej frakcji, kartę frakcji, układ macierzysty, 17 znaczników kontroli, 16 dowodzenia, 1 promissory note, 2 technologie frakcyjne, 3 liderów, mecha i komponenty specjalne. Niewybrane frakcje odłóż do pudełka.</li>
      <li><b>Kolory i planety:</b> wybierzcie różne kolory; 63 plastikowe jednostki, command sheet, leader sheet, 33 karty technologii, 5 promissory notes na kolor. Połączcie odpowiednie talie z kartami frakcji; agenta, dowódcę i bohatera umieśćcie właściwą stroną startową. Weźcie odkryte karty planet macierzystych.</li>
      <li><b>Galaktyka:</b> rozłóżcie mapę dokładnie według grafiki, dołączcie systemy macierzyste.${creuss?' Widma z Creussa: #17 w pozycji domowej, #51 poza galaktyką, połączone przez delta.':''} ${state.board_layout==='hyperlanes'?' Korytarze #83A–88A ułóżcie dokładnie z widoczną orientacją.':''}${compensation?'<ul>'+compensation+'</ul>':''}</li>
      <li><b>Wormhole Nexus:</b> połóżcie #81 poza główną galaktyką, stroną nieaktywną (tylko gamma) do góry; 3 żetony gamma obok.</li>
      <li><b>Żetony planszy:</b> Custodians na Mecatol Rex; po jednym Frontier Token w każdym systemie bez planet (również anomalie bez planet i Brama Creuss, nigdy korytarze). Heksy: ${frontier.join(', ')||'brak'}. Niewykorzystane frontier odłóżcie, attachment tokens obok mapy.</li>
      <li><b>Talie i pula:</b> oddzielnie potasujcie Action, Agenda, Stage I, Stage II, Secret Objective, Relic i każdą Exploration. Przygotujcie Trade Goods, Fighter i Infantry; karty planet oraz zdolności planet legendarnych.</li>
      <li><b>Strategie:</b> 8 odkrytych kart strategii przy Speakerze. W fazie strategii ${playerCount()<=4?'każdy wybiera 2 karty':'każdy wybiera 1 kartę'}.</li>
      <li><b>Startowe technologie i jednostki:</b> zgodnie z planszetkami frakcji; zastosujcie dodatkowe instrukcje frakcyjne. Command Tokens: 3 Tactic, 3 Fleet, 2 Strategy.</li>
      <li><b>Cele i VP:</b> każdy losuje 2 Secret Objectives, zachowuje 1, pozostałe wtasujcie. Tor ${state.vp_target?state.vp_target+' VP':'10 lub 14 VP (ustalcie)'}${state.board_layout==='large'?' - instrukcja rekomenduje 14 VP dla dużej galaktyki':''}, znaczniki na 0. Speaker wykłada 5 zakrytych Stage I i 5 zakrytych Stage II, odkrywa pierwsze 2 Stage I.</li>
      </ol>
      ${empyrean?'<p class="note">Empirianie: ich homeworld jest mgławicą. W nowych pokojach walidator stosuje ostrożne odczytanie zasady o sąsiedztwie anomalii również do niego.</p>':''}`;
  }

  function render() {
    if (!state) return;
    $('welcome').hidden = true;
    $('draftUI').hidden = false;
    $('roomLabel').textContent = state.id;
    $('currentTableName').textContent = state.table_name || ('Stół '+state.id);
    $('currentFactionMode').textContent = `${playerCount()} graczy · ${layoutLabel(state.board_layout)} · ${modeLabel(state.faction_mode)}`;
    $('saveTable').hidden = false;
    $('newTableLink').hidden = false;
    homeIndices = Array.isArray(state.home_indices) && state.home_indices.length === playerCount()
      ? state.home_indices : [19, 24, 28, 33];
    if(Array.isArray(state.positions))positions=state.positions;
    $('boardTitle').textContent=`Mapa · ${playerCount()} graczy · ${layoutLabel(state.board_layout)}`;
    $('boardMeta').innerHTML=`<span>${positions.length} pól razem</span><span>${Object.keys(state.fixed_hyperlanes||{}).length} korytarzy</span><span>${Math.max(...positions.map(p=>p.ring))} pierścienie</span><span>${state.blue_per_player} niebieskich + ${state.red_per_player} czerwonych / gracz${state.extra_red_count?' + 1 czerwony Speakera':''}</span>`;
    $('legacyWarning').hidden=!(state.board_version===1 && playerCount()===4 && homeIndices.some(i=>i===19||i===28));
    renderSetupChecklist();
    $('invite').value = `${location.origin}/r/${state.id}`;
    $('connState').textContent = 'Synchronizacja online';
    renderPlayers();
    drawBoard();
    renderRight();
    renderPlacementHistory();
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
    } catch(error) { showError(error.message); }
    finally { polling = false; }
  }

  // Delegated events also work when the hand is refreshed after each move.
  $('rightBody').addEventListener('pointerover', (e) => {
    if (e.pointerType === 'touch' || !state) return;
    if (e.target.closest('[data-legendary-card]')) return;
    const card = e.target.closest('[data-preview-tile]');
    if (!card || !$('rightBody').contains(card)) return;
    const id = Number(card.dataset.previewTile);
    const tile = (state.my_hand || []).find(t => Number(t.id) === id);
    if (tile) showTilePreview(tile, e);
  });
  $('rightBody').addEventListener('pointermove', (e) => {
    if (e.pointerType !== 'touch') moveTilePreview(e);
  });
  $('rightBody').addEventListener('pointerout', (e) => {
    const card = e.target.closest('[data-preview-tile]');
    if (!card || (e.relatedTarget && card.contains(e.relatedTarget))) return;
    hideTilePreview();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { hideTilePreview(); hideAbilityPreview(); }
  });
  window.addEventListener('blur', () => { hideTilePreview(); hideAbilityPreview(); });
  window.addEventListener('scroll', () => { hideTilePreview(); hideAbilityPreview(); }, {passive: true});

  // Event delegation keeps the card preview alive after every room refresh.
  // It also works for the tiny ability name on the SVG map.
  document.addEventListener('pointerover', (e) => {
    if (e.pointerType === 'touch') return;
    const trigger = e.target.closest?.('[data-legendary-card]');
    if (!trigger) return;
    showAbilityPreview(trigger.getAttribute('data-legendary-card'), e);
  });
  document.addEventListener('pointermove', (e) => {
    if (!abilityPreview.hidden && e.target.closest?.('[data-legendary-card]')) moveAbilityPreview(e);
  });
  document.addEventListener('pointerout', (e) => {
    const trigger = e.target.closest?.('[data-legendary-card]');
    if (!trigger || (e.relatedTarget && trigger.contains(e.relatedTarget))) return;
    hideAbilityPreview();
  });
  document.addEventListener('focusin', (e) => {
    const trigger = e.target.closest?.('[data-legendary-card]');
    if (!trigger) return;
    const r = trigger.getBoundingClientRect();
    showAbilityPreview(trigger.getAttribute('data-legendary-card'), {clientX:r.right,clientY:r.bottom});
  });
  document.addEventListener('focusout', (e) => {
    if (e.target.closest?.('[data-legendary-card]')) hideAbilityPreview();
  });
  document.addEventListener('click', (e) => {
    const trigger = e.target.closest?.('[data-legendary-card]');
    if (!trigger) return;
    e.preventDefault();
    e.stopPropagation();  // A card preview must NEVER select/place a system tile.
    if (abilityPreview.hidden) {
      const r = trigger.getBoundingClientRect();
      showAbilityPreview(trigger.getAttribute('data-legendary-card'), {clientX:r.right,clientY:r.bottom});
    } else hideAbilityPreview();
  }, true);
  $('historyFilter').onchange = (event) => {
    historyFilter = event.target.value;
    if (state) renderPlacementHistory();
  };
  $('historyEntries').onclick = (event) => {
    const entry = event.target.closest('[data-history-index]');
    if (!entry || !state) return;
    inspectedIndex = Number(entry.dataset.historyIndex);
    drawBoard();
    renderHexDetails();
    $('board').scrollIntoView({behavior: 'smooth', block: 'center'});
  };

  function updateNewBoardOptions(){
    const n=Number($('newPlayerCount').value);
    const select=$('newBoardLayout');
    const last=select.value;
    select.innerHTML='<option value="standard">Standardowa · bez korytarzy</option>'+
      (n===5?'<option value="hyperlanes">5 graczy · z korytarzami (PoK)</option>':'')+
      (n===6?'<option value="large">6 graczy · duża galaktyka (4 pierścienie)</option>':'');
    if(Array.from(select.options).some(o=>o.value===last))select.value=last;
    const spec=n===3?[6,2,24,28]:n===4?[5,3,32,37]:n===5?(select.value==='hyperlanes'?[3,2,25,37]:[4,2,31,37]):select.value==='large'?[6,3,54,61]:[3,2,30,37];
    $('newBoardSummary').textContent=`${n} graczy · ${spec[0]} niebieskich + ${spec[1]} czerwonych na osobę · ${spec[2]} heksów do ułożenia · ${spec[3]} pól razem.`+(n===5&&select.value==='standard'?' Speaker dokłada 1 dodatkowy czerwony heks; trzy pozycje dostają 2, 4 i 2 TG.':'')+(select.value==='large'?' Instrukcja zaleca 14 VP.':'');
    if(select.value==='large')$('newVpTarget').value='14';
  }
  $('newPlayerCount').onchange=updateNewBoardOptions;
  $('newBoardLayout').onchange=updateNewBoardOptions;
  updateNewBoardOptions();

  $('createRoom').onclick = async () => {
    $('createRoom').disabled = true;
    try {
      const r = await libraryApi('/api/rooms','POST',{table_name:$('newTableName').value.trim(),faction_mode:$('newFactionMode').value,player_count:Number($('newPlayerCount').value),board_layout:$('newBoardLayout').value,vp_target:Number($('newVpTarget').value)});
      localStorage.setItem(`ti4-draft:admin:${r.room_id}`, r.admin_token);
      location.href = r.path;
    } catch (e) { showError(e.message); $('createRoom').disabled = false; }
  };
  $('copyLink').onclick = async () => {
    try { await navigator.clipboard.writeText($('invite').value); $('copyLink').textContent = 'Skopiowano'; }
    catch { $('invite').focus(); $('invite').select(); document.execCommand('copy'); $('copyLink').textContent = 'Skopiowano'; }
  };
  $('startMap').onclick = () => act('start');
  $('saveTable').onclick = saveCurrentTable;
  $('refreshTables').onclick = () => loadTableHistory(true);
  $('toggleTables').onclick = () => {
    const panel=$('tableHistoryPanel');
    panel.hidden=!panel.hidden;
    $('toggleTables').setAttribute('aria-expanded',String(!panel.hidden));
    if(!panel.hidden){void loadTableHistory(true);panel.scrollIntoView({behavior:'smooth',block:'start'});}
  };
  $('download').onclick = () => {
    if (state?.stage !== 'done') return;
    const payload = {
      type:'TI4_POK_MULTIPLAYER_DRAFT',
      playerCount:playerCount(),
      boardLayout:state.board_layout||'standard',
      boardVersion:state.board_version||1,
      vpTarget:state.vp_target,
      positions,
      fixedHyperlanes:state.fixed_hyperlanes||{},
      tradeGoods:state.trade_goods||[],
      tableName: state.table_name || ('Stół '+state.id),
      factionMode: state.faction_mode || 'random',
      placementHistory: state.placement_history || [],
      players: state.seats.map((s,i)=>({name:s.name,faction:s.choice,homeIndex:homeIndices[i], startingTradeGoods:state.trade_goods?.[i]||0, ...(s.choice === "Widma z Creussa" ? {boardTile:17,homeTile:51,homeOutsideGalaxy:true} : {})})),
      speaker: state.seats[state.speaker].name,
      center:'Mecatol Rex',
      wormholeNexus:'Poza galaktyką; strona nieaktywna (tylko tunel gamma)',
      tiles: Object.entries(state.placed).map(([index,t]) => ({
        index:Number(index), ...positionAt(index), ...t,
      })),
      frontierTokens: [
        ...Object.entries(state.placed).filter(([,tile]) => !tile.planets?.length).map(([index,tile])=>({position:Number(index),tileId:tile.id})),
        ...state.seats.flatMap((s,i)=>s.choice === 'Widma z Creussa' ? [{position:homeIndices[i],tileId:17,reason:'Brama Creuss nie ma planet'}] : []),
      ],
      note: 'Dane heksów podstawki i Proroctwa królów. Porównaj grafikę kafelka z zewnętrznym katalogiem. Na układach bez planet należy umieścić żetony pogranicza.',
    };
    const blob = new Blob([JSON.stringify(payload,null,2)],{type:'application/json'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `TI4_${playerCount()}_graczy_${state.id}.json`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href),1500);
  };
  $('myName').value = localStorage.getItem('ti4-draft:last-name') || '';
  if (roomId) {
    $('tableHistoryPanel').hidden=true;
    $('toggleTables').setAttribute('aria-expanded','false');
    refresh(true); setInterval(()=>refresh(),1900);
  } else {
    $('connState').textContent = 'Nowy stół';
    $('newTableLink').hidden=true;
    $('toggleTables').hidden=true;
  }
  void loadTableHistory(true);
})();