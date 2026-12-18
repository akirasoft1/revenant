// services/GitHubAppClient.js
// Read-only GitHub App client for the factory watcher (Node twin of
// agent-sidecar/src/github_app.py). A short-lived RS256 JWT signed with the
// app's private key is exchanged for an installation token narrowed to one
// repo and the permissions the caller asks for. The token is cached until 5
// minutes before it expires and minted by one caller at a time. The key file
// is read at mint time, so a rotated Secret needs no restart.
//
// Errors never carry a token or key material.
'use strict';

const crypto = require('crypto');
const fs = require('fs');

const API_BASE = 'https://api.github.com';
const TOKEN_REFRESH_MARGIN_MS = 300 * 1000;
const JWT_BACKDATE_S = 60; // tolerate clock skew between us and GitHub
const JWT_LIFETIME_S = 540; // GitHub's cap is 600
const PER_PAGE = 100;
const MAX_PAGES = 100;
const MAX_REQUESTS = 100;
const HEADERS = { Accept: 'application/vnd.github+json', 'User-Agent': 'revenant-factory' };

const b64 = (v) => Buffer.from(typeof v === 'string' ? v : JSON.stringify(v)).toString('base64url');

class GitHubAppClient {
  /**
   * @param {Object} opts
   * @param {string} opts.appId
   * @param {string} opts.installationId
   * @param {string} opts.privateKeyPath - PEM file
   * @param {string} opts.repo - "owner/name"
   * @param {Object} opts.permissions - e.g. { issues: 'read' }
   * @param {number} [opts.timeoutMs=15000] - per HTTP request
   * @param {Function} [opts.fetch] - fetch implementation (tests)
   * @param {Function} [opts.clock] - () => epoch ms (tests)
   */
  constructor({ appId, installationId, privateKeyPath, repo, permissions, timeoutMs = 15000, fetch: fetchImpl, clock } = {}) {
    this.appId = String(appId);
    this.installationId = String(installationId);
    this.privateKeyPath = privateKeyPath;
    this.repo = repo;
    this.permissions = permissions;
    this.timeoutMs = timeoutMs;
    this._fetch = fetchImpl || ((...args) => globalThis.fetch(...args));
    this._clock = clock || Date.now;
    this._token = null;
    this._expiresAtMs = 0;
    this._minting = null;
  }

  _appJwt() {
    const now = Math.floor(this._clock() / 1000);
    const head = b64({ alg: 'RS256', typ: 'JWT' });
    const body = b64({ iat: now - JWT_BACKDATE_S, exp: now - JWT_BACKDATE_S + JWT_LIFETIME_S, iss: this.appId });
    let key;
    try {
      key = fs.readFileSync(this.privateKeyPath);
      const sig = crypto.sign('RSA-SHA256', Buffer.from(`${head}.${body}`), key).toString('base64url');
      return `${head}.${body}.${sig}`;
    } catch (err) {
      // The original message could echo key material.
      throw new Error(`could not sign a GitHub App JWT from ${this.privateKeyPath}: ${err.code || err.name}`);
    }
  }

  async _do(url, init) {
    const resp = await this._fetch(url, { ...init, signal: AbortSignal.timeout(this.timeoutMs) });
    let body = null;
    try {
      const text = await resp.text();
      body = text ? JSON.parse(text) : null;
    } catch (_) {
      body = null;
    }
    return { status: resp.status, ok: resp.ok, body };
  }

  async _mint() {
    const jwt = this._appJwt();
    const r = await this._do(`${API_BASE}/app/installations/${this.installationId}/access_tokens`, {
      method: 'POST',
      headers: { ...HEADERS, Authorization: `Bearer ${jwt}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ repositories: [this.repo.split('/').pop()], permissions: this.permissions }),
    });
    if (r.status !== 201 || !r.body || typeof r.body.token !== 'string' || !r.body.token) {
      throw new Error(`GitHub token request failed: HTTP ${r.status}${r.body && r.body.message ? `: ${r.body.message}` : ''}`);
    }
    const exp = Date.parse(r.body.expires_at);
    this._token = r.body.token;
    this._expiresAtMs = Number.isFinite(exp) ? exp : this._clock() + 3600 * 1000;
    return this._token;
  }

  /** The App itself (its `slug`, for one). Authenticated by the App JWT. */
  async getApp() {
    const r = await this._do(`${API_BASE}/app`, {
      method: 'GET', headers: { ...HEADERS, Authorization: `Bearer ${this._appJwt()}` },
    });
    if (!r.ok) {
      throw new Error(`GitHub GET /app failed: HTTP ${r.status}${r.body && r.body.message ? `: ${r.body.message}` : ''}`);
    }
    return r.body;
  }

  async _tokenValue() {
    if (this._token && this._expiresAtMs - this._clock() > TOKEN_REFRESH_MARGIN_MS) return this._token;
    if (!this._minting) {
      this._minting = this._mint().finally(() => { this._minting = null; });
    }
    return this._minting;
  }

  async _get(url) {
    for (let retried = false; ; retried = true) {
      const token = await this._tokenValue();
      const r = await this._do(url, { method: 'GET', headers: { ...HEADERS, Authorization: `Bearer ${token}` } });
      if (r.status === 401 && !retried) {
        this._token = null; // revoked or expired early: mint once more
        continue;
      }
      if (!r.ok) {
        throw new Error(`GitHub GET ${url.replace(API_BASE, '')} failed: HTTP ${r.status}${r.body && r.body.message ? `: ${r.body.message}` : ''}`);
      }
      return r.body;
    }
  }

  /**
   * GET a list under /repos/{repo}{path}, following pages of 100.
   * @param {string} path - e.g. '/issues'
   * @param {Object} [params] - query parameters
   * @returns {Promise<Array>}
   */
  async getAll(path, params = {}) {
    const out = [];
    for (let page = 1; page <= MAX_PAGES; page++) {
      const qs = new URLSearchParams({ ...params, per_page: String(PER_PAGE), page: String(page) });
      const items = await this._get(`${API_BASE}/repos/${this.repo}${path}?${qs}`);
      if (!Array.isArray(items)) throw new Error(`GitHub ${path} did not return a list`);
      out.push(...items);
      if (items.length < PER_PAGE) return out;
    }
    throw new Error(`GitHub ${path} returned more than ${MAX_PAGES} pages`);
  }

  /**
   * Like getAll, for a list sorted by `updated` ascending with a `since`
   * filter. Page numbers would skip an item when one on an earlier page is
   * edited or deleted mid-listing, so after a full page the next request moves
   * `since` to the last item's updated_at instead. `since` is inclusive, so the
   * boundary item comes back: results are deduped by node_id, newest copy wins.
   * When a full page does not move the cursor (100+ items share a timestamp),
   * page numbers cover that timestamp only. Throws past MAX_REQUESTS.
   * @param {string} path
   * @param {Object} params - must include `since`
   * @returns {Promise<Array>}
   */
  async getAllSince(path, params) {
    const byId = new Map();
    const unkeyed = [];
    let cursor = params.since;
    let page = null; // only set while paging within one timestamp
    for (let requests = 0; requests < MAX_REQUESTS; requests++) {
      const qs = new URLSearchParams({ ...params, since: cursor, per_page: String(PER_PAGE) });
      if (page) qs.set('page', String(page));
      const items = await this._get(`${API_BASE}/repos/${this.repo}${path}?${qs}`);
      if (!Array.isArray(items)) throw new Error(`GitHub ${path} did not return a list`);
      for (const item of items) {
        if (!item.node_id) { unkeyed.push(item); continue; }
        const old = byId.get(item.node_id);
        if (!old || Date.parse(item.updated_at) >= Date.parse(old.updated_at)) byId.set(item.node_id, item);
      }
      if (items.length < PER_PAGE) return [...byId.values(), ...unkeyed];
      const last = items[items.length - 1].updated_at;
      if (Date.parse(last) > Date.parse(cursor)) {
        cursor = last;
        page = null;
      } else {
        page = (page || 1) + 1;
      }
    }
    throw new Error(`GitHub ${path} needed more than ${MAX_REQUESTS} requests`);
  }
}

module.exports = GitHubAppClient;
