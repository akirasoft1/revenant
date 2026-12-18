// services/GitHubWatchService.js
// DMs the owner about everything a "factory" GitHub account posts to the repo:
// issues, PRs, comments, review comments and reviews. A repeated DM is
// acceptable; a lost one is not: send first, record the GitHub node ID after,
// and move the cursor only past a poll in which every DM was delivered.
//
// Polls the list endpoints with `since` (update time) instead of the Events
// API, which can lag by hours. The cursor trails the poll's start by 2
// minutes, so the overlap re-reads recent posts; the node-ID record makes
// that harmless. Shares only Mongo `github_posts` with the Python side.
'use strict';

const logger = require('../logger');

const OVERLAP_MS = 120 * 1000;
const MAX_TITLE_CHARS = 200;
const DM_LIMIT = 2000;

// Untrusted text in a DM: one line, no Markdown, no mention or channel syntax.
function safeText(text, max = MAX_TITLE_CHARS) {
  const oneLine = String(text ?? '').replace(/[\p{Cc}\p{Cf}\u2028\u2029]+/gu, ' ').replace(/\s+/g, ' ').trim();
  const cut = oneLine.length > max ? `${oneLine.slice(0, max)}…` : oneLine;
  return cut.replace(/[\\`*_~|>#[\]()<@:!-]/g, '\\$&');
}

const numberFrom = (url) => {
  const m = /\/(\d+)$/.exec(String(url || ''));
  return m ? Number(m[1]) : null;
};

class GitHubWatchService {
  constructor({ github, mongoService, discordClient, config }) {
    this.github = github;
    this.mongo = mongoService;
    this.discordClient = discordClient;
    this.cfg = config.githubWatch;
    this.timer = null;
    this.polling = false;
  }

  async start() {
    const c = this.cfg;
    if (!c.enabled) return false;
    const missing = [];
    if (!c.appId) missing.push('GITHUB_APP_ID');
    if (!c.installationId) missing.push('GITHUB_APP_INSTALLATION_ID');
    if (!c.factoryLogins || c.factoryLogins.length === 0) missing.push('GITHUB_FACTORY_LOGINS');
    if (!c.notifyUserId) missing.push('GITHUB_NOTIFY_USER_ID (or BOT_ADMIN_USER_IDS)');
    if (missing.length) {
      logger.error(`GitHub watcher not started, missing: ${missing.join(', ')}`);
      return false;
    }
    if (this.timer) return true;
    this.timer = setInterval(() => this.poll(), c.intervalMs);
    this.timer.unref();
    await this.poll();
    logger.info(`GitHub watcher started for ${c.repo}, every ${c.intervalMs}ms`);
    return true;
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  /** One pass. Never throws. */
  async poll() {
    if (this.polling) {
      logger.debug('GitHub watcher: previous poll still running, skipping this tick');
      return;
    }
    this.polling = true;
    try {
      await this._poll();
    } catch (err) {
      logger.error(`GitHub watcher poll failed: ${err.stack || err.message}`);
    } finally {
      this.polling = false;
    }
  }

  async _poll() {
    const pollStart = Date.now();
    const state = await this.mongo.getGitHubWatchState();
    if (!state) {
      // First start: no backlog of DMs for older posts.
      await this.mongo.saveGitHubWatchState({ startedAt: new Date(pollStart), since: new Date(pollStart) });
      return;
    }
    const sinceIso = new Date(state.since).toISOString();
    const startedAtMs = new Date(state.startedAt).getTime();
    const logins = new Set(this.cfg.factoryLogins.map((l) => l.toLowerCase()));
    const params = { sort: 'updated', direction: 'asc', since: sinceIso };

    const [issues, issueComments, pullComments] = await Promise.all([
      this.github.getAll('/issues', { state: 'all', ...params }),
      this.github.getAll('/issues/comments', params),
      this.github.getAll('/pulls/comments', params),
    ]);

    let clean = true;
    const titles = new Map(issues.map((i) => [i.number, i.title]));
    const candidates = [];
    const add = (item, created, fields) => {
      if (!item.user || !logins.has(String(item.user.login).toLowerCase())) return;
      const at = Date.parse(created);
      if (!item.node_id || !Number.isFinite(at) || at < startedAtMs) return;
      candidates.push({ nodeId: item.node_id, url: item.html_url, at, ...fields });
    };

    for (const i of issues) {
      add(i, i.created_at, { kind: i.pull_request ? 'PR' : 'issue', title: i.title, number: i.pull_request ? null : i.number });
    }
    for (const c of issueComments) {
      const n = numberFrom(c.issue_url);
      add(c, c.created_at, { kind: 'comment', title: titles.get(n) ?? `#${n}` });
    }
    for (const c of pullComments) {
      const n = numberFrom(c.pull_request_url);
      add(c, c.created_at, { kind: 'review comment', title: titles.get(n) ?? `#${n}` });
    }
    // Reviews have no `since`: fetch them for every PR updated in the window,
    // whoever opened it (a factory reviewer may review the owner's PR).
    for (const pr of issues.filter((i) => i.pull_request)) {
      try {
        for (const r of await this.github.getAll(`/pulls/${pr.number}/reviews`)) {
          if (r.state === 'PENDING' || !r.submitted_at) continue;
          add(r, r.submitted_at, { kind: `review (${String(r.state).toLowerCase()})`, title: pr.title });
        }
      } catch (err) {
        clean = false;
        logger.error(`GitHub watcher: could not fetch reviews for PR #${pr.number}: ${err.message}`);
      }
    }

    candidates.sort((a, b) => a.at - b.at);
    const seen = new Set();
    for (const post of candidates) {
      if (seen.has(post.nodeId)) continue;
      seen.add(post.nodeId);
      if (!(await this._deliver(post))) clean = false;
    }

    if (clean) {
      await this.mongo.saveGitHubWatchState({ startedAt: state.startedAt, since: new Date(pollStart - OVERLAP_MS) });
    }
  }

  // true when the post is notified (now or before); false on any delivery problem.
  async _deliver(post) {
    try {
      if (await this.mongo.hasGitHubNotification(post.nodeId)) return true;
      await this._send(post);
      await this.mongo.recordGitHubNotification(post.nodeId, post.url);
      logger.info(`GitHub watcher: notified about ${post.kind} ${post.url}`);
      return true;
    } catch (err) {
      logger.error(`GitHub watcher: delivery failed for ${post.kind} ${post.url}, will retry: ${err.message}`);
      return false;
    }
  }

  async _requesterLine(number) {
    if (number == null) return null;
    try {
      const row = await this.mongo.getGitHubPost(number);
      if (!row || !/^\d+$/.test(String(row.requester_id))) return null;
      const where = /^\d+$/.test(String(row.channel_id)) ? ` in <#${row.channel_id}>` : '';
      return `Requested by <@${row.requester_id}>${where}`;
    } catch (err) {
      logger.warn(`GitHub watcher: could not look up the requester of #${number}: ${err.message}`);
      return null;
    }
  }

  async _send(post) {
    const lines = [`**GitHub ${post.kind}:** ${safeText(post.title)}`, `<${post.url}>`];
    const requester = await this._requesterLine(post.number);
    if (requester) lines.push(requester);
    const user = await this.discordClient.users.fetch(this.cfg.notifyUserId);
    await user.send({ content: lines.join('\n').slice(0, DM_LIMIT), allowedMentions: { parse: [] } });
  }
}

module.exports = GitHubWatchService;
