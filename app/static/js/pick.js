/* Выбор «за»/«против» с карточек людей. Выбор хранится в localStorage до конца суток UTC, отправка — одним голосом. */
(function () {
  var I = window.PICK_I18N || {}, KEY = 'wv_pick';
  var today = function () { return new Date().toISOString().slice(0, 10); };
  function load() { try { var d = JSON.parse(localStorage.getItem(KEY)); if (d && d.day === today()) return d; } catch (e) {} return {day: today(), plus: null, minus: null}; }
  function save(d) { try { localStorage.setItem(KEY, JSON.stringify(d)); } catch (e) {} }
  var st = load();
  var bar = document.getElementById('pickbar'), card = document.getElementById('rate');
  var box = card && card.querySelector('#rate-comment'), left = card && card.querySelector('#rate-left');

  function chip(el, side) {
    var v = st[side]; el.textContent = '';
    var icon = document.createElement('b'); icon.textContent = (side === 'plus' ? '\u263A ' : '\u2639 ') + I[side] + ': ';
    el.appendChild(icon);
    if (!v) { var e = document.createElement('i'); e.textContent = '\u2014'; el.appendChild(e); return; }
    el.appendChild(document.createTextNode(v.name + ' '));
    var x = document.createElement('button'); x.type = 'button'; x.className = 'rp'; x.title = I.remove; x.textContent = '\u2715';
    x.onclick = function () { st[side] = null; save(st); render(); };
    el.appendChild(x);
  }
  function render() {
    if (bar) {
      var any = st.plus || st.minus; bar.hidden = !any;
      chip(document.getElementById('pb-plus'), 'plus'); chip(document.getElementById('pb-minus'), 'minus');
      var ok = (st.plus || st.minus) && !(st.plus && st.minus && st.plus.id === st.minus.id);
      document.getElementById('pb-send').disabled = !ok;
      var m = document.getElementById('pb-msg'); if (!m.dataset.keep) m.textContent = any && !ok ? I.same : '';
    }
    if (card) {
      var id = +card.dataset.id;
      card.querySelectorAll('.mask').forEach(function (b) {
        var on = st[b.dataset.side] && st[b.dataset.side].id === id; b.classList.toggle('on', !!on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    }
  }
  function count() { left.textContent = 280 - box.value.length; }

  if (card) {
    var id = +card.dataset.id, name = card.dataset.name;
    var mine = st.plus && st.plus.id === id ? st.plus : (st.minus && st.minus.id === id ? st.minus : null);
    if (mine) box.value = mine.comment || '';
    box.addEventListener('input', function () {
      count(); ['plus', 'minus'].forEach(function (s) { if (st[s] && st[s].id === id) { st[s].comment = box.value; save(st); } });
    });
    card.querySelectorAll('.mask').forEach(function (b) {
      b.addEventListener('click', function () {
        var side = b.dataset.side, other = side === 'plus' ? 'minus' : 'plus';
        if (st[side] && st[side].id === id) st[side] = null;
        else { st[side] = {id: id, name: name, comment: box.value}; if (st[other] && st[other].id === id) st[other] = null; }
        save(st); render();
      });
    });
    count();
  }
  var send = document.getElementById('pb-send');
  if (send) send.addEventListener('click', function () {
    var m = document.getElementById('pb-msg'); m.dataset.keep = '1'; m.textContent = I.working; send.disabled = true;
    fetch('/api/vote', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({
      plus_id: st.plus ? st.plus.id : null, minus_id: st.minus ? st.minus.id : null,
      plus_comment: st.plus ? st.plus.comment || '' : '', minus_comment: st.minus ? st.minus.comment || '' : '',
      token: localStorage.getItem('vt')})})
    .then(function (r) { return r.json(); }).then(function (j) {
      if (j.ok) { st = {day: today(), plus: null, minus: null}; save(st); m.textContent = I.sent; render(); return; }
      var map = {already_voted: I.already, closed: I.closed, comment_contact: I.contact, rate_limited: I.limit, ip_limit: I.limit, same_person: I.same};
      m.textContent = map[j.error] || I.generic; send.disabled = false;
    }).catch(function () { m.textContent = I.generic; send.disabled = false; });
  });
  render();
})();
