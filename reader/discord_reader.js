// Theme engine: Discord channel reader (human + automated channels, "dom-v7").
// v7: embeds kept up to 3,000 chars (automated channels post their content as embeds).
// Paste into the Discord tab with Claude in Chrome's javascript tool. READ-ONLY:
// it only reads the page DOM and scrolls the message list. It never types, clicks, reacts or uses
// the user's token. Validated on 28 Nov 2026 against "Undefined X Subs".
//
// Usage (one script call each; the tool times out after ~45 s, so long work runs in the background):
//   1. paste this file                                   -> defines window.__TE
//   2. __TE.start(guild, [[name, channelId, stopAtId|null], ...])   (stopAtId = cursor from
//      `python run.py discord-cursors`; null = read to the channel start)
//   3. poll: __TE.status()  until done
//   4. __TE.exportParts()  -> number of parts; then for k in parts: __TE.show(k) and read the
//      page with get_page_text (each part is padded past 50,000 chars so the tool saves it to a
//      file; the payload sits between @@Pk/n@@ and @@E@@). Reassemble, save as
//      data/discord/inbox/<stamp>_<server>.json and run `python run.py discord-import <file>`.
//
// Lessons built in: channels are switched in-page (history.pushState) and every message element
// is checked against the channel id (li#chat-messages-<channel>-<message>), so stale messages from
// the previous channel are never kept; the reader waits for the page title to show the channel;
// it scrolls DOWN to the newest message first (Discord opens at the first unread), then UP to the
// start or the cursor in small steps (jumping skips lazily-loaded batches); every field is read
// from the message's own id (a reply's quoted preview has its own message-content element).
(function () {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const big = (a, b) => (a.length !== b.length ? a.length - b.length : (a < b ? -1 : a > b ? 1 : 0));

  async function readChannel(channelId, chName, stopAtId) {
    let ok = false;
    for (let i = 0; i < 40; i++) { if (document.title.includes(chName)) { ok = true; break; } await sleep(250); }
    if (!ok) return { err: 'title never showed ' + chName };
    await sleep(2500);
    const got = new Map(); let wrong = 0;
    const scroller = () => {
      const ol = document.querySelector('ol[data-list-id="chat-messages"]'); if (!ol) return null;
      let p = ol.parentElement;
      while (p && !(p.scrollHeight > p.clientHeight + 10 && getComputedStyle(p).overflowY !== 'visible')) p = p.parentElement;
      return p;
    };
    function harvest() {
      for (const li of document.querySelectorAll('li[id^="chat-messages-"]')) {
        const [, , ch, mid] = li.id.split('-'); if (ch !== channelId) { wrong++; continue; }
        if (got.has(mid)) continue;
        const uname = li.querySelector('#message-username-' + mid + ' [class*="username"]') || li.querySelector('#message-username-' + mid);
        const time = li.querySelector('#message-timestamp-' + mid) || [...li.querySelectorAll('time[datetime]')].pop();
        const content = li.querySelector('#message-content-' + mid);
        const acc = li.querySelector('#message-accessories-' + mid);
        const reply = li.querySelector('[id^="message-reply-context-"]');
        const atts = [...li.querySelectorAll('a[href*="/attachments/"], img[src*="/attachments/"], video[src*="/attachments/"]')].map(a => (a.href || a.src).split('?')[0]);
        const links = [...(content ? content.querySelectorAll('a[href]') : []), ...(acc ? acc.querySelectorAll('a[href]') : [])]
          .map(a => a.href).filter(h => !h.includes('/attachments/') && !h.includes('discord.com/channels'));
        got.set(mid, { id: mid, author: uname ? uname.textContent.trim() : null, ts: time ? time.getAttribute('datetime') : null,
          text: content ? content.innerText.trim() : '', embed: acc ? acc.innerText.trim().slice(0, 4000) : '',
          reply: reply ? reply.innerText.trim().slice(0, 160) : '', atts: [...new Set(atts)].length,
          links: [...new Set(links)].slice(0, 6), bot: !!li.querySelector('[class*="botTag"]') });
      }
    }
    let rounds = 0, stable = 0, reachedEnd = false, reachedStart = false, reachedStop = false;
    while (rounds < 300) { // phase 1: down to the newest message
      rounds++; const before = got.size; harvest(); const sc = scroller();
      if (!sc) { if (rounds > 4) { reachedEnd = true; break; } await sleep(800); continue; }
      const atBottom = sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 4;
      if (atBottom && got.size === before) { if (++stable >= 4) { reachedEnd = true; break; } } else stable = 0;
      sc.scrollTop = Math.min(sc.scrollHeight, sc.scrollTop + sc.clientHeight * 0.6); await sleep(700);
    }
    stable = 0;
    while (rounds < 700) { // phase 2: up to the start or to the cursor
      rounds++; const before = got.size; harvest();
      const ids = [...got.keys()].sort(big);
      if (stopAtId && ids.length && big(ids[0], stopAtId) <= 0) { reachedStop = true; break; }
      const w = [...document.querySelectorAll('h3, h1')].find(h => /^Welcome to /i.test(h.textContent.trim()));
      if (w) { reachedStart = true; harvest(); break; }
      const sc = scroller(); if (!sc) break;
      if (sc.scrollTop <= 0 && got.size === before) { if (++stable >= 6) break; } else stable = 0;
      sc.scrollTop = Math.max(0, sc.scrollTop - sc.clientHeight * 0.6); await sleep(800);
    }
    const arr = [...got.values()].sort((a, b) => big(a.id, b.id)); let la = null;
    for (const m of arr) { if (m.author) la = m.author; else m.author = la; }
    return { stat: { n: arr.length, first: arr[0] && arr[0].ts, last: arr.length ? arr[arr.length - 1].ts : null, rounds,
      reachedEnd, reachedStart, reachedStop, wrong, stop_at: stopAtId || null }, msgs: arr };
  }

  const clean = s => (s || '').replace(/(https?:\/\/[^\s?#]+)[?#][^\s]*/g, '$1');
  const emb = s => clean(s).replace(/(^|\n)\d+\s*\n?Add Reaction/g, '').replace(/Add Reaction/g, '').replace(/[^\x09\x0A\x20-\x7E -￿]/g, '').trim();
  const JOIN = /(just showed up|joined the party|slid into the server|hopped into the server|just landed|is here\.|appeared\.|Say hi!|Glad you're here|Good to see you|Yay you made it|Everyone welcome|We hope you brought pizza|Wave to say hi)/;

  function dump(text) {
    let d = document.getElementById('__dump');
    if (!d) { d = document.createElement('article'); d.id = '__dump';
      d.style.cssText = 'position:fixed;inset:0;z-index:99999;background:#fff;color:#000;overflow:auto;white-space:pre-wrap;font:11px monospace;padding:8px';
      document.body.appendChild(d); }
    d.textContent = text; return text.length;
  }

  window.__TE = {
    all: {}, job: { done: true },
    start(guild, channels, server) {
      this.guild = guild; this.server = server || ''; this.all = {}; this.job = { done: false, cur: null, err: null };
      (async () => {
        try {
          for (const [name, id, stop] of channels) {
            this.job.cur = name;
            history.pushState({}, '', `/channels/${guild}/${id}`); dispatchEvent(new PopStateEvent('popstate'));
            this.all[id] = Object.assign({ name }, await readChannel(id, name, stop || null));
          }
        } catch (e) { this.job.err = String(e); }
        this.job.done = true;
      })();
      return 'started';
    },
    status() {
      return JSON.stringify({ job: this.job, ch: Object.values(this.all).map(v => v.name + ':' + (v.err || [v.stat.n, v.stat.reachedEnd, v.stat.reachedStart || v.stat.reachedStop, v.stat.wrong].join('/'))) });
    },
    exportParts(N = 46000) {
      const out = { server: this.server, guild: this.guild, fetched_at: new Date().toISOString(), reader: 'dom-v7', channels: {} };
      for (const [id, v] of Object.entries(this.all)) {
        const msgs = [];
        for (const m of (v.msgs || [])) {
          if (!m.author && JOIN.test(m.text || '')) continue;
          const o = { id: m.id, author: m.author, ts: m.ts };
          if (m.text) o.text = clean(m.text);
          const e = emb(m.embed); if (e) o.embed = /PNG|IHDR/.test(e) ? e.split('\n').slice(0, 3).join(' ').replace(/[^\x20-\x7E]/g, '').slice(0, 120) : e.slice(0, 3000);
          if (m.reply) o.reply = clean(m.reply); if (m.atts) o.atts = m.atts; if (m.links.length) o.links = m.links.map(clean); if (m.bot) o.bot = true;
          msgs.push(o);
        }
        out.channels[id] = { name: v.name, stat: Object.assign({}, v.stat || { err: v.err }), msgs };
      }
      const s = JSON.stringify(out); this.parts = [];
      for (let i = 0; i < s.length; i += N) this.parts.push(s.slice(i, i + N));
      return this.parts.length;
    },
    show(k) { // padded past the page-text tool's 50,000-char cap so its output is saved to a file
      const body = '@@P' + k + '/' + this.parts.length + '@@' + this.parts[k] + '@@E@@';
      return dump(body + '.'.repeat(Math.max(0, 53000 - body.length)));
    },
  };
  return 'reader ready';
})();
