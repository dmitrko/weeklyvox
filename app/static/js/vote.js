(function () {
  var form = document.getElementById('vf'), I = window.VOTE_I18N, sel = {plus: null, minus: null};
  try { localStorage.setItem('vt', form.dataset.token); } catch (e) {}
  var msg = document.getElementById('msg');

  function debounce(f, ms) { var t; return function () { var a = arguments, c = this; clearTimeout(t); t = setTimeout(function () { f.apply(c, a); }, ms); }; }

  document.querySelectorAll('.pick').forEach(function (box) {
    var side = box.dataset.side, input = box.querySelector('input'), list = box.querySelector('.sugg'), chosen = box.querySelector('.chosen');
    function choose(p) {
      sel[side] = p.id; input.value = p.name; list.hidden = true;
      chosen.hidden = false; chosen.textContent = p.name + (p.description ? ' — ' + p.description : '');
    }
    input.addEventListener('input', debounce(function () {
      sel[side] = null; chosen.hidden = true;
      var q = input.value.trim();
      if (q.length < 2) { list.hidden = true; return; }
      fetch('/api/persons?q=' + encodeURIComponent(q)).then(function (r) { return r.json(); }).then(function (items) {
        list.innerHTML = '';
        items.forEach(function (p) {
          var li = document.createElement('li');
          if (p.photo) { var im = document.createElement('img'); im.src = p.photo; im.width = im.height = 32; li.appendChild(im); }
          var sp = document.createElement('span'); sp.textContent = p.name; var sm = document.createElement('small'); sm.textContent = p.description;
          li.appendChild(sp); li.appendChild(sm);
          li.addEventListener('mousedown', function (e) { e.preventDefault(); choose(p); });
          list.appendChild(li);
        });
        list.hidden = !items.length;
      });
    }, 200));
    input.addEventListener('blur', function () { setTimeout(function () { list.hidden = true; }, 150); });
  });

  // ALTCHA-совместимый proof-of-work: ищем number, для которого sha256(salt+number) == challenge
  async function solveCaptcha() {
    if (form.dataset.captcha !== '1') return '';
    var ch = await (await fetch('/api/altcha')).json(), enc = new TextEncoder();
    for (var n = 0; n <= ch.maxnumber; n++) {
      var h = await crypto.subtle.digest('SHA-256', enc.encode(ch.salt + n));
      var hex = Array.prototype.map.call(new Uint8Array(h), function (b) { return b.toString(16).padStart(2, '0'); }).join('');
      if (hex === ch.challenge) return btoa(JSON.stringify({algorithm: ch.algorithm, challenge: ch.challenge, number: n, salt: ch.salt, signature: ch.signature}));
    }
    return '';
  }

  // решение капчи начинаем считать, как только человек начал заполнять форму, чтобы к отправке оно было готово
  var capPromise = null;
  function ensureCaptcha() { if (!capPromise) capPromise = solveCaptcha(); return capPromise; }
  form.addEventListener('focusin', ensureCaptcha);

  form.addEventListener('submit', async function (e) {
    e.preventDefault();
    if (!sel.plus && !sel.minus) { msg.textContent = I.pick; return; }
    if (sel.plus && sel.plus === sel.minus) { msg.textContent = I.same; return; }
    var btn = document.getElementById('go'); btn.disabled = true; msg.textContent = I.working;
    try {
      var captcha = await ensureCaptcha(); capPromise = null;  // решение одноразовое
      var r = await fetch('/api/vote', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({
        plus_id: sel.plus || null, minus_id: sel.minus || null, plus_comment: document.getElementById('plus_comment').value,
        minus_comment: document.getElementById('minus_comment').value, altcha: captcha, token: localStorage.getItem('vt')})});
      var j = await r.json();
      if (j.ok) { form.hidden = true; document.getElementById('done').hidden = false; startTimer(); return; }
      var map = {captcha: I.captcha, already_voted: I.already, closed: I.closed, comment_contact: I.contact, rate_limited: I.limit, ip_limit: I.limit, same_person: I.same};
      msg.textContent = map[j.error] || I.generic;
    } catch (err) { msg.textContent = I.generic; }
    btn.disabled = false;
  });

  function startTimer() {
    var el = document.getElementById('timer'), end = new Date(el.dataset.end).getTime() + 1000;
    function tick() { var s = Math.max(0, Math.floor((end - Date.now()) / 1000)), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
      el.textContent = String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0'); }
    tick(); setInterval(tick, 1000);
  }
})();
