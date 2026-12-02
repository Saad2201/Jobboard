'use strict';

function projectConfig(urlText, keyText) {
  const url = new URL(urlText.trim());
  if (url.protocol !== 'https:' || !/^[a-z0-9-]+\.supabase\.co$/.test(url.hostname) ||
      url.username || url.password || url.port || url.pathname !== '/' || url.search || url.hash) {
    throw Error('Enter the HTTPS project URL from the Supabase Connect dialog.');
  }
  const key = keyText.trim();
  let publicKey = /^sb_publishable_[A-Za-z0-9_-]+$/.test(key);
  if (!publicKey && key.split('.').length === 3) {
    try { publicKey = JSON.parse(dec.decode(from64(key.split('.')[1]))).role === 'anon'; } catch {}
  }
  if (!publicKey) throw Error('Enter a publishable key or a legacy anon key.');
  return {url:url.origin, key};
}

async function projectProof(session, url) {
  return base64(await crypto.subtle.sign('HMAC', session.cloudKey, enc.encode('sfcc-tracker-sync-v1/' + url)));
}

function aheadOfCloud(local, remote) {
  for (const [url, record] of Object.entries(local)) {
    for (const field of ['applied','saved','note']) {
      const a = record[field], b = remote[url]?.[field];
      if (a && (!b || a.time > b.time || (a.time === b.time && a.actor > b.actor))) return true;
    }
  }
  return false;
}

class TrackerCloud {
  constructor(session) {
    this.session = session;
    this.storageKey = dataKey + '/supabase';
    this.changeCount = 0;
    this.running = false;
    this.again = false;
  }

  status(message) { $('cloud-status').textContent = message; }

  async start() {
    $('sync-link').onclick = () => { $('device-settings').open = true; };
    $('sync-settings').onsubmit = event => {
      event.preventDefault();
      try { this.configure(this.formConfig()); }
      catch (error) { $('setup-status').textContent = error.message; }
    };
    $('setup-sql').onclick = () => this.setupSQL();
    $('retry').onclick = () => this.schedule();
    this.status('Saved on this device · Cloud sync is off');
    try {
      const response = await fetch('./sync-config.json', {cache:'no-store'});
      if (!response.ok) throw Error('Cannot load sync settings');
      const defaults = await response.json();
      if (defaults.url) {
        this.configure(projectConfig(defaults.url, defaults.key));
        $('sync-settings').hidden = true;
        $('setup-hint').hidden = true;
        $('sync-help').textContent = 'Your notes, saved jobs and applied marks sync automatically when you unlock this board.';
      } else if (!this.config) {
        const cached = JSON.parse(localStorage.getItem(this.storageKey) || 'null');
        if (cached?.url) this.configure(projectConfig(cached.url, cached.key));
      }
    } catch { if (!this.config) this.status('Device only · Reload to check sync settings'); }
    window.addEventListener('online', () => this.schedule());
    window.addEventListener('focus', () => this.schedule());
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') this.schedule();
    });
    setInterval(() => { if (!document.hidden) this.schedule(); }, 30000);
  }

  formConfig() {
    try { return projectConfig($('project-url').value, $('project-key').value); }
    catch (error) { throw Error(error.name === 'TypeError' ? 'Enter your Supabase project URL.' : error.message); }
  }

  configure(config) {
    this.config = config;
    $('project-url').value = config.url;
    $('project-key').value = config.key;
    try { localStorage.setItem(this.storageKey, JSON.stringify(config)); } catch {}
    $('setup-status').textContent = '';
    $('retry').hidden = false;
    this.status('Connecting to Supabase…');
    this.schedule();
  }

  async setupSQL() {
    try {
      const config = this.formConfig();
      const proof = await projectProof(this.session, config.url);
      const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', enc.encode(proof)));
      const verifier = Array.from(digest, n => n.toString(16).padStart(2,'0')).join('');
      const response = await fetch('./tracker.sql');
      if (!response.ok) throw Error('Setup SQL could not be loaded.');
      const sql = (await response.text()).replace('__SFCC_VERIFIER__', verifier);
      try {
        await navigator.clipboard.writeText(sql);
        $('setup-status').textContent = 'SQL copied. Run it once in the project’s SQL Editor, then choose Connect sync.';
      } catch {
        const file = URL.createObjectURL(new Blob([sql], {type:'text/plain'}));
        const link = document.createElement('a');
        link.href = file; link.download = 'sfcc-tracker-setup.sql'; link.click();
        setTimeout(() => URL.revokeObjectURL(file), 2000);
        $('setup-status').textContent = 'Setup SQL downloaded. Run it once in the project’s SQL Editor, then choose Connect sync.';
      }
    } catch (error) { $('setup-status').textContent = error.message; }
  }

  edited() {
    this.changeCount++;
    if (this.config) {
      this.status('Cloud sync pending');
      this.schedule(650);
    }
  }

  schedule(delay = 0) {
    if (!this.config) return;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.run(), delay);
  }

  async exchange(config, proof, expected_version = null, payload = null) {
    const response = await fetch(config.url + '/rest/v1/rpc/sfcc_tracker_sync', {
      method:'POST', credentials:'omit', redirect:'error', cache:'no-store',
      signal:AbortSignal.timeout(12000),
      headers:{apikey:config.key, 'Content-Type':'application/json'},
      body:JSON.stringify({proof, expected_version, payload})
    });
    if (!response.ok) {
      if (response.status === 404) throw Error('Run the setup SQL in this project.');
      if ([401,403].includes(response.status)) throw Error('Check the project key and tracker setup.');
      throw Error('Supabase returned HTTP ' + response.status + '.');
    }
    const state = await response.json();
    if (!Number.isSafeInteger(state?.version) || state.version < 0 ||
        typeof state.accepted !== 'boolean' || (state.version > 0 && !state.box)) {
      throw Error('Unexpected response from the sync project.');
    }
    return state;
  }

  async run() {
    if (this.running) { this.again = true; return; }
    this.running = true;
    const s = this.session, config = this.config;
    try {
      const proof = await projectProof(s, config.url);
      let state = await this.exchange(config, proof);
      for (let attempt = 0; attempt < 4 && this.config === config; attempt++) {
        const remote = state.box ? await readBox(s, state.box) : {};
        if (this.config !== config) return;
        if (merge(s, remote)) { await persist(s); draw(); }
        const sequence = this.changeCount;
        if (aheadOfCloud(s.records, remote)) {
          const box = await pack(s);
          if (this.config !== config) return;
          state = await this.exchange(config, proof, state.version, box);
          if (!state.accepted) continue;
        }
        if (this.config === config && this.changeCount === sequence) {
          this.status('Synced to Supabase');
          $('setup-hint').hidden = true;
        } else this.again = true;
        return;
      }
      this.again = true;
    } catch (error) {
      if (this.config === config) {
        const message = error instanceof TypeError || error.name === 'TimeoutError'
          ? 'Check your connection.' : error.message;
        this.status('Cloud sync pending · ' + message);
      }
    } finally {
      this.running = false;
      if (this.again) { this.again = false; this.schedule(700); }
    }
  }
}
