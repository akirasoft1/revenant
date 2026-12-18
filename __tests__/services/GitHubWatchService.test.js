jest.mock('../../logger', () => ({ info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() }));

const logger = require('../../logger');
const GitHubWatchService = require('../../services/GitHubWatchService');

const T0 = Date.parse('2026-12-18T12:00:00Z');
const iso = (offsetS) => new Date(T0 + offsetS * 1000).toISOString();
const REPO = '/repos';

describe('GitHubWatchService', () => {
  let github, mongo, user, discord, config, state, notified, posts, svc, items;

  const issue = (n, login, extra = {}) => ({
    node_id: `I_${n}`, number: n, title: `Issue ${n}`, html_url: `https://github.com/o/r/issues/${n}`,
    user: { login }, created_at: iso(-10), updated_at: iso(-5), ...extra,
  });
  const make = () => new GitHubWatchService({ github, mongoService: mongo, discordClient: discord, config });
  const sent = () => user.send.mock.calls.map((c) => c[0]);

  beforeEach(() => {
    jest.useFakeTimers({ now: T0 });
    jest.clearAllMocks();
    items = { issues: [], issueComments: [], pullComments: [], reviews: {} };
    const since = async (p) => {
      if (p === '/issues') return items.issues;
      if (p === '/issues/comments') return items.issueComments;
      if (p === '/pulls/comments') return items.pullComments;
      throw new Error(`unexpected ${p}`);
    };
    github = {
      getApp: jest.fn(async () => ({ slug: 'factory-bot' })),
      getAllSince: jest.fn(since),
      getAll: jest.fn(async (p) => {
        const m = /^\/pulls\/(\d+)\/reviews$/.exec(p);
        if (m) {
          const r = items.reviews[m[1]];
          if (r instanceof Error) throw r;
          return r || [];
        }
        throw new Error(`unexpected ${p}`);
      }),
    };
    state = { startedAt: new Date(T0 - 3600 * 1000), since: new Date(T0 - 3600 * 1000) };
    notified = new Set();
    posts = {};
    mongo = {
      getGitHubWatchState: jest.fn(async () => state),
      saveGitHubWatchState: jest.fn(async (s) => { state = s; }),
      hasGitHubNotification: jest.fn(async (id) => notified.has(id)),
      recordGitHubNotification: jest.fn(async (id) => { notified.add(id); }),
      getGitHubPost: jest.fn(async (n) => posts[n] || null),
      getGitHubPostByRequestId: jest.fn(async (id) => posts[id] || null),
    };
    user = { send: jest.fn().mockResolvedValue({}) };
    discord = { users: { fetch: jest.fn().mockResolvedValue(user) } };
    config = { githubWatch: { enabled: true, repo: 'o/r', appId: '1', installationId: '2', factoryLogins: ['Factory-Bot', 'Factory-Bot[bot]'], notifyUserId: '999', intervalMs: 60000 } };
  });
  afterEach(() => { svc && svc.stop(); jest.useRealTimers(); });

  describe('start', () => {
    it('returns false silently when disabled', async () => {
      config.githubWatch.enabled = false;
      expect(await make().start()).toBe(false);
      expect(logger.error).not.toHaveBeenCalled();
    });

    it.each([['appId', 'GITHUB_APP_ID'], ['installationId', 'GITHUB_APP_INSTALLATION_ID'], ['factoryLogins', 'GITHUB_FACTORY_LOGINS', []], ['notifyUserId', 'GITHUB_NOTIFY_USER_ID']])('names missing %s', async (key, env, val = '') => {
      config.githubWatch[key] = val;
      expect(await make().start()).toBe(false);
      expect(logger.error.mock.calls.map((c) => c[0]).join('\n')).toContain(env);
    });

    it('first start saves startedAt = since = now and sends nothing for older posts', async () => {
      state = null;
      items.issues = [issue(1, 'factory-bot', { created_at: iso(-100) })];
      svc = make();
      expect(await svc.start()).toBe(true);
      await jest.advanceTimersByTimeAsync(0);
      expect(mongo.saveGitHubWatchState).toHaveBeenCalledWith({ startedAt: new Date(T0), since: new Date(T0) });
      expect(user.send).not.toHaveBeenCalled();
    });

    it('polls right away and then every intervalMs; the timer is unref-ed', async () => {
      svc = make();
      await svc.start();
      await jest.advanceTimersByTimeAsync(0);
      expect(github.getAllSince).toHaveBeenCalledTimes(3);
      await jest.advanceTimersByTimeAsync(60000);
      expect(github.getAllSince).toHaveBeenCalledTimes(6);
      expect(svc.timer.hasRef()).toBe(false);
      svc.stop();
      await jest.advanceTimersByTimeAsync(120000);
      expect(github.getAllSince).toHaveBeenCalledTimes(6);
    });

    it('never throws when the first poll cannot reach Mongo', async () => {
      mongo.getGitHubWatchState.mockRejectedValue(new Error('mongo down'));
      svc = make();
      await expect(svc.start()).resolves.toBe(true);
      await jest.advanceTimersByTimeAsync(0);
      expect(logger.error).toHaveBeenCalled();
    });

    it('resolves while the first poll never settles, and the poll still ran', async () => {
      github.getAllSince.mockImplementation(() => new Promise(() => {}));
      svc = make();
      await expect(svc.start()).resolves.toBe(true);
      await jest.advanceTimersByTimeAsync(0);
      expect(github.getAllSince).toHaveBeenCalled();
    });

    it('logs the watched logins and warns about each one without the [bot] suffix', async () => {
      config.githubWatch.factoryLogins = ['my-app[bot]', 'plainuser'];
      github.getApp.mockResolvedValue({ slug: 'my-app' });
      svc = make();
      await svc.start();
      expect(logger.info.mock.calls.map((c) => c[0]).join('\n')).toMatch(/my-app\[bot\].*plainuser/);
      const warns = logger.warn.mock.calls.map((c) => c[0]);
      expect(warns).toHaveLength(1);
      expect(warns[0]).toContain('plainuser');
    });

    it('logs an error naming the expected login when the App is not in the list', async () => {
      github.getApp.mockResolvedValue({ slug: 'real-slug' });
      svc = make();
      await svc.start();
      await jest.advanceTimersByTimeAsync(0);
      expect(logger.error).toHaveBeenCalledTimes(1);
      expect(logger.error.mock.calls[0][0]).toContain('real-slug[bot]');
    });

    it('accepts the App login in any case', async () => {
      config.githubWatch.factoryLogins = ['FACTORY-bot[BOT]'];
      svc = make();
      await svc.start();
      await jest.advanceTimersByTimeAsync(0);
      expect(github.getApp).toHaveBeenCalledTimes(1);
      expect(logger.error).not.toHaveBeenCalled();
      expect(logger.warn).not.toHaveBeenCalled();
    });

    it.each([
      ['fails', async () => { throw new Error('HTTP 502'); }],
      ['has no slug', async () => ({})],
    ])('warns and carries on when the login check %s', async (_name, impl) => {
      config.githubWatch.factoryLogins = ['factory-bot[bot]'];
      github.getApp.mockImplementation(impl);
      svc = make();
      await expect(svc.start()).resolves.toBe(true);
      await jest.advanceTimersByTimeAsync(0);
      expect(logger.warn).toHaveBeenCalledTimes(1);
      expect(logger.error).not.toHaveBeenCalled();
      expect(github.getAllSince).toHaveBeenCalledTimes(3);
    });

    it('a login check that never settles delays neither start() nor the first poll', async () => {
      github.getApp.mockImplementation(() => new Promise(() => {}));
      svc = make();
      await expect(svc.start()).resolves.toBe(true);
      await jest.advanceTimersByTimeAsync(0);
      expect(github.getApp).toHaveBeenCalled();
      expect(github.getAllSince).toHaveBeenCalledTimes(3);
    });
  });

  describe('poll', () => {
    beforeEach(() => { svc = make(); });

    it('sends one DM each for an issue, PR, issue comment, review comment and submitted review', async () => {
      items.issues = [
        issue(1, 'factory-bot'),
        issue(2, 'FACTORY-BOT', { pull_request: {}, html_url: 'https://github.com/o/r/pull/2' }),
        issue(3, 'someone-else'),
      ];
      items.issueComments = [
        { node_id: 'IC_1', issue_url: `https://api.github.com/repos/o/r/issues/1`, html_url: 'https://github.com/o/r/issues/1#c1', user: { login: 'factory-bot' }, created_at: iso(-4) },
        { node_id: 'IC_2', issue_url: `https://api.github.com/repos/o/r/issues/1`, html_url: 'https://github.com/o/r/issues/1#c2', user: { login: 'human' }, created_at: iso(-4) },
      ];
      items.pullComments = [
        { node_id: 'PC_1', pull_request_url: `https://api.github.com/repos/o/r/pulls/2`, html_url: 'https://github.com/o/r/pull/2#r1', user: { login: 'factory-bot' }, created_at: iso(-3) },
      ];
      items.reviews = { 2: [
        { node_id: 'R_1', state: 'APPROVED', html_url: 'https://github.com/o/r/pull/2#rev1', user: { login: 'factory-bot' }, submitted_at: iso(-2) },
        { node_id: 'R_2', state: 'PENDING', html_url: 'x', user: { login: 'factory-bot' }, submitted_at: null },
        { node_id: 'R_3', state: 'COMMENTED', html_url: 'x', user: { login: 'human' }, submitted_at: iso(-2) },
      ] };
      await svc.poll();
      const msgs = sent().map((m) => m.content);
      expect(msgs).toHaveLength(5);
      expect(msgs[0]).toMatch(/issue/i);
      expect(msgs[0]).toContain('Issue 1');
      expect(msgs[0]).toContain('https://github.com/o/r/issues/1');
      expect(msgs[1]).toMatch(/PR/);
      expect(msgs[1]).toContain('https://github.com/o/r/pull/2');
      expect(msgs[2]).toMatch(/comment/i);
      expect(msgs[3]).toMatch(/review comment/i);
      expect(msgs[4]).toMatch(/review/i);
      expect(msgs[4]).toMatch(/APPROVED/i);
      // The pending review was skipped, not treated as an unusable post.
      expect(state.since).toEqual(new Date(T0 - 120 * 1000));
      expect(logger.error).not.toHaveBeenCalled();
      expect(discord.users.fetch).toHaveBeenCalledWith('999');
    });

    it('fetches reviews for every updated PR, whoever opened it', async () => {
      items.issues = [issue(2, 'owner', { pull_request: {} })];
      items.reviews = { 2: [{ node_id: 'R_1', state: 'CHANGES_REQUESTED', html_url: 'https://github.com/o/r/pull/2#r', user: { login: 'factory-bot' }, submitted_at: iso(-2) }] };
      await svc.poll();
      expect(sent()).toHaveLength(1);
    });

    it('queries with since, oldest-first sorting and sends DMs oldest first', async () => {
      items.issues = [issue(1, 'factory-bot', { created_at: iso(-5) })];
      items.issueComments = [{ node_id: 'IC_1', issue_url: 'https://api.github.com/repos/o/r/issues/1', html_url: 'u', user: { login: 'factory-bot' }, created_at: iso(-50) }];
      await svc.poll();
      expect(github.getAllSince).toHaveBeenCalledWith('/issues', { state: 'all', sort: 'updated', direction: 'asc', since: expect.any(String) });
      expect(sent()[0].content).toMatch(/comment/i);
      expect(sent()[1].content).toMatch(/issue/i);
    });

    it('includes the requester and channel when github_posts has the issue', async () => {
      items.issues = [issue(7, 'factory-bot')];
      posts[7] = { requester_id: '111', channel_id: '222' };
      await svc.poll();
      expect(sent()[0].content).toContain('<@111>');
      expect(sent()[0].content).toContain('<#222>');
      expect(sent()[0].allowedMentions).toEqual({ parse: [] });
    });

    it('still sends without the requester line when getGitHubPost fails or finds nothing', async () => {
      items.issues = [issue(7, 'factory-bot'), issue(8, 'factory-bot')];
      mongo.getGitHubPost.mockRejectedValueOnce(new Error('x'));
      await svc.poll();
      expect(sent()).toHaveLength(2);
      expect(sent()[0].content).not.toContain('<@');
    });

    describe('requester by request ID', () => {
      const RID = '0123456789abcdef0123456789abcdef';
      const marker = (id) => `<!-- revenant-request: ${id} -->`;
      beforeEach(() => { posts[RID] = { requester_id: '111', channel_id: '222', number: null }; });

      it('falls back to the marker when no row has the number yet', async () => {
        items.issues = [issue(7, 'factory-bot', { body: `text\n\n${marker(RID)}\n` })];
        await svc.poll();
        expect(sent()[0].content).toContain('Requested by <@111> in <#222>');
      });

      it('does not use the marker when a row has the number', async () => {
        posts[7] = { requester_id: '333', channel_id: '222' };
        items.issues = [issue(7, 'factory-bot', { body: marker(RID) })];
        await svc.poll();
        expect(sent()[0].content).toContain('<@333>');
        expect(mongo.getGitHubPostByRequestId).not.toHaveBeenCalled();
      });

      it.each([
        ['text after the marker', `${marker(RID)}\nmore`],
        ['an ID in another format', marker('not-a-request-id')],
        ['uppercase hex', marker(RID.toUpperCase())],
        ['a longer ID', marker(`${RID}0`)],
        ['no marker', 'text'],
        ['no body', null],
      ])('makes no lookup for %s', async (_name, body) => {
        items.issues = [issue(7, 'factory-bot', { body })];
        await svc.poll();
        expect(sent()).toHaveLength(1);
        expect(sent()[0].content).not.toContain('Requested by');
        expect(mongo.getGitHubPostByRequestId).not.toHaveBeenCalled();
      });

      it('ignores the marker on PRs and on issues by anyone else', async () => {
        items.issues = [
          issue(7, 'someone-else', { body: marker(RID) }),
          issue(8, 'factory-bot', { body: marker(RID), pull_request: {} }),
        ];
        await svc.poll();
        expect(sent()).toHaveLength(1);
        expect(mongo.getGitHubPostByRequestId).not.toHaveBeenCalled();
      });
    });

    it('keeps untrusted titles from pinging, breaking lines or faking the link', async () => {
      items.issues = [issue(9, 'factory-bot', { title: `@everyone <@123> <#456>\nRequested by <@777>\n[click](https://evil.example)${'x'.repeat(3000)}` })];
      posts[9] = { requester_id: '111', channel_id: '222' };
      await svc.poll();
      const { content, allowedMentions } = sent()[0];
      expect(allowedMentions).toEqual({ parse: [] });
      expect(content.length).toBeLessThanOrEqual(2000);
      expect(content).not.toContain('<@123>');
      expect(content).not.toContain('<@777>');
      expect(content).not.toContain('[click](');
      expect(content.split('\n').filter((l) => l.startsWith('Requested by'))).toHaveLength(1);
      expect(content.split('\n')).toHaveLength(3); // title, link, requester
    });

    it('records the notification only after the send resolves', async () => {
      items.issues = [issue(1, 'factory-bot')];
      let release;
      user.send.mockImplementation(() => new Promise((r) => { release = r; }));
      const p = svc.poll();
      await jest.advanceTimersByTimeAsync(0);
      expect(mongo.recordGitHubNotification).not.toHaveBeenCalled();
      release({});
      await p;
      expect(mongo.recordGitHubNotification).toHaveBeenCalledWith('I_1', 'https://github.com/o/r/issues/1');
    });

    it('sends again when a crash happened between send and record', async () => {
      items.issues = [issue(1, 'factory-bot')];
      mongo.recordGitHubNotification.mockRejectedValueOnce(new Error('mongo gone'));
      await svc.poll();
      expect(logger.error).toHaveBeenCalled();
      expect(mongo.saveGitHubWatchState).not.toHaveBeenCalled();
      await svc.poll();
      expect(sent()).toHaveLength(2);
    });

    it('a failed send does not stop the others, holds since, logs at error, and is the only retry', async () => {
      items.issues = [issue(1, 'factory-bot'), issue(2, 'factory-bot', { created_at: iso(-9) })];
      const before = state.since;
      user.send.mockRejectedValueOnce(new Error('cannot DM'));
      await svc.poll();
      expect(sent()).toHaveLength(2);
      expect(logger.error).toHaveBeenCalled();
      expect(state.since).toBe(before);
      user.send.mockClear();
      await svc.poll();
      expect(sent()).toHaveLength(1);
      expect(sent()[0].content).toContain('Issue 1'); // the failed one, not the delivered one
    });

    it('after a clean poll since is the poll start minus 120s', async () => {
      await svc.poll();
      expect(mongo.saveGitHubWatchState).toHaveBeenCalledWith({
        startedAt: new Date(T0 - 3600 * 1000), since: new Date(T0 - 120 * 1000),
      });
    });

    it('sends once for a post seen twice in the overlap or edited later', async () => {
      items.issues = [issue(1, 'factory-bot')];
      await svc.poll();
      await svc.poll();
      items.issues = [issue(1, 'factory-bot', { updated_at: iso(500) })];
      await svc.poll();
      expect(sent()).toHaveLength(1);
    });

    it('ignores a post created before startedAt even if edited now', async () => {
      items.issues = [issue(1, 'factory-bot', { created_at: new Date(T0 - 7200 * 1000).toISOString() })];
      await svc.poll();
      expect(user.send).not.toHaveBeenCalled();
    });

    it('leaves since alone on a GitHub error and never throws', async () => {
      github.getAllSince.mockRejectedValue(new Error('rate limited'));
      await expect(svc.poll()).resolves.toBeUndefined();
      expect(mongo.saveGitHubWatchState).not.toHaveBeenCalled();
      expect(logger.error).toHaveBeenCalled();
    });

    it('leaves since alone on a Mongo error and never throws', async () => {
      items.issues = [issue(1, 'factory-bot')];
      mongo.hasGitHubNotification.mockRejectedValue(new Error('mongo down'));
      await expect(svc.poll()).resolves.toBeUndefined();
      expect(user.send).not.toHaveBeenCalled();
      expect(mongo.saveGitHubWatchState).not.toHaveBeenCalled();
    });

    it('a failed review fetch still sends the rest but holds since', async () => {
      items.issues = [issue(1, 'factory-bot'), issue(2, 'owner', { pull_request: {} })];
      items.reviews = { 2: new Error('502') };
      await svc.poll();
      expect(sent()).toHaveLength(1);
      expect(mongo.saveGitHubWatchState).not.toHaveBeenCalled();
      expect(logger.error).toHaveBeenCalled();
    });

    it('logs a skipped tick at error once the running poll is older than 5 intervals, at most once per 5 intervals', async () => {
      github.getAllSince.mockImplementation(() => new Promise(() => {}));
      svc.poll();
      await jest.advanceTimersByTimeAsync(0);
      await jest.advanceTimersByTimeAsync(60000);
      await svc.poll();
      expect(logger.error).not.toHaveBeenCalled();
      await jest.advanceTimersByTimeAsync(5 * 60000);
      await svc.poll();
      expect(logger.error).toHaveBeenCalledTimes(1);
      await svc.poll();
      expect(logger.error).toHaveBeenCalledTimes(1);
      await jest.advanceTimersByTimeAsync(5 * 60000);
      await svc.poll();
      expect(logger.error).toHaveBeenCalledTimes(2);
      expect(github.getAllSince).toHaveBeenCalledTimes(3); // only the one stuck poll
    });

    it('treats a factory post without a node_id or with a bad date as a failure, with its URL', async () => {
      items.issues = [
        issue(1, 'factory-bot', { node_id: undefined }),
        issue(2, 'factory-bot', { created_at: 'garbage' }),
        issue(3, 'factory-bot'),
      ];
      await svc.poll();
      expect(sent()).toHaveLength(1);
      const errs = logger.error.mock.calls.map((c) => c[0]).join('\n');
      expect(errs).toContain('https://github.com/o/r/issues/1');
      expect(errs).toContain('https://github.com/o/r/issues/2');
      expect(mongo.saveGitHubWatchState).not.toHaveBeenCalled();
    });

    it('does not cut a title through an emoji', async () => {
      items.issues = [issue(1, 'factory-bot', { title: `${'a'.repeat(199)}\u{1F600}b` })];
      await svc.poll();
      const { content } = sent()[0];
      expect(content).toContain('\u{1F600}');
      expect(content).not.toMatch(/[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/);
    });

    it('skips a tick while a poll is running', async () => {
      let release;
      const gate = new Promise((r) => { release = r; });
      github.getAllSince.mockImplementation(async () => { await gate; return []; });
      const first = svc.poll();
      await svc.poll();
      expect(mongo.getGitHubWatchState).toHaveBeenCalledTimes(1);
      release();
      await first;
      await svc.poll();
      expect(mongo.getGitHubWatchState).toHaveBeenCalledTimes(2);
    });
  });
});
