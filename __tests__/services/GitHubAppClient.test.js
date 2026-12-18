jest.mock('../../logger', () => ({ info: jest.fn(), warn: jest.fn(), error: jest.fn(), debug: jest.fn() }));

const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const GitHubAppClient = require('../../services/GitHubAppClient');

function res(status, body, headers = {}) {
  return { ok: status >= 200 && status < 300, status, headers: { get: (k) => headers[k.toLowerCase()] ?? null }, text: async () => JSON.stringify(body) };
}

describe('GitHubAppClient', () => {
  let dir, keyPath, publicKey, fetchImpl, now;
  const permissions = { issues: 'read', pull_requests: 'read' };
  const make = () => new GitHubAppClient({
    appId: '123', installationId: '456', privateKeyPath: keyPath, repo: 'owner/revenant',
    permissions, fetch: fetchImpl, clock: () => now,
  });
  const expiresIn = (s) => new Date(now + s * 1000).toISOString();

  beforeAll(() => {
    const pair = crypto.generateKeyPairSync('rsa', { modulusLength: 2048 });
    publicKey = pair.publicKey;
    dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ghapp-'));
    keyPath = path.join(dir, 'key.pem');
    fs.writeFileSync(keyPath, pair.privateKey.export({ type: 'pkcs8', format: 'pem' }));
  });
  afterAll(() => fs.rmSync(dir, { recursive: true, force: true }));

  beforeEach(() => {
    now = Date.parse('2026-12-18T12:00:00Z');
    fetchImpl = jest.fn();
  });

  it('mints a narrowed token with an RS256 JWT', async () => {
    fetchImpl
      .mockResolvedValueOnce(res(201, { token: 'tok-1', expires_at: expiresIn(3600) }))
      .mockResolvedValueOnce(res(200, [{ id: 1 }]));
    await make().getAll('/issues', { state: 'all' });

    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe('https://api.github.com/app/installations/456/access_tokens');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({ repositories: ['revenant'], permissions });
    const [h, p, s] = init.headers.Authorization.replace('Bearer ', '').split('.');
    expect(JSON.parse(Buffer.from(h, 'base64url'))).toEqual({ alg: 'RS256', typ: 'JWT' });
    const claims = JSON.parse(Buffer.from(p, 'base64url'));
    expect(claims.iss).toBe('123');
    expect(claims.exp - claims.iat).toBeLessThanOrEqual(600);
    expect(claims.iat).toBeLessThanOrEqual(now / 1000);
    expect(crypto.verify('RSA-SHA256', Buffer.from(`${h}.${p}`), publicKey, Buffer.from(s, 'base64url'))).toBe(true);

    const [dataUrl, dataInit] = fetchImpl.mock.calls[1];
    expect(dataUrl).toBe('https://api.github.com/repos/owner/revenant/issues?state=all&per_page=100&page=1');
    expect(dataInit.headers.Authorization).toBe('Bearer tok-1');
  });

  it('caches the token until 5 minutes before expiry, then mints again', async () => {
    fetchImpl
      .mockResolvedValueOnce(res(201, { token: 'tok-1', expires_at: expiresIn(3600) }))
      .mockResolvedValueOnce(res(200, []))
      .mockResolvedValueOnce(res(200, []))
      .mockResolvedValueOnce(res(201, { token: 'tok-2', expires_at: expiresIn(7200) }))
      .mockResolvedValueOnce(res(200, []));
    const c = make();
    await c.getAll('/issues');
    now += 3200 * 1000; // 400s left: still cached
    await c.getAll('/issues');
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    now += 200 * 1000; // 200s left: inside the margin
    await c.getAll('/issues');
    expect(fetchImpl.mock.calls[4][1].headers.Authorization).toBe('Bearer tok-2');
  });

  it('follows pages of 100 until a short page', async () => {
    const full = Array.from({ length: 100 }, (_, i) => ({ id: i }));
    fetchImpl
      .mockResolvedValueOnce(res(201, { token: 't', expires_at: expiresIn(3600) }))
      .mockResolvedValueOnce(res(200, full))
      .mockResolvedValueOnce(res(200, [{ id: 100 }]));
    const out = await make().getAll('/issues/comments');
    expect(out).toHaveLength(101);
    expect(fetchImpl.mock.calls[2][0]).toContain('page=2');
  });

  it('throws without leaking the token when GitHub answers an error', async () => {
    fetchImpl
      .mockResolvedValueOnce(res(201, { token: 'secret-token', expires_at: expiresIn(3600) }))
      .mockResolvedValueOnce(res(500, { message: 'boom' }));
    const err = await make().getAll('/issues').catch((e) => e);
    expect(err.message).toMatch(/500/);
    expect(err.message).not.toMatch(/secret-token/);
  });

  it('re-mints once after a 401 on data', async () => {
    fetchImpl
      .mockResolvedValueOnce(res(201, { token: 't1', expires_at: expiresIn(3600) }))
      .mockResolvedValueOnce(res(401, { message: 'Bad credentials' }))
      .mockResolvedValueOnce(res(201, { token: 't2', expires_at: expiresIn(3600) }))
      .mockResolvedValueOnce(res(200, [{ id: 1 }]));
    expect(await make().getAll('/issues')).toEqual([{ id: 1 }]);
  });

  describe('getApp', () => {
    it('calls GET /app with the App JWT, not an installation token', async () => {
      fetchImpl.mockResolvedValueOnce(res(200, { slug: 'my-app' }));
      expect(await make().getApp()).toEqual({ slug: 'my-app' });
      expect(fetchImpl).toHaveBeenCalledTimes(1);
      const [url, init] = fetchImpl.mock.calls[0];
      expect(url).toBe('https://api.github.com/app');
      expect(init.method).toBe('GET');
      const [h, p, s] = init.headers.Authorization.replace('Bearer ', '').split('.');
      expect(crypto.verify('RSA-SHA256', Buffer.from(`${h}.${p}`), publicKey, Buffer.from(s, 'base64url'))).toBe(true);
    });

    it('throws with the status and no JWT on an error', async () => {
      fetchImpl.mockResolvedValueOnce(res(401, { message: 'Bad credentials' }));
      const err = await make().getApp().catch((e) => e);
      expect(err.message).toMatch(/401: Bad credentials/);
      expect(err.message).not.toContain(fetchImpl.mock.calls[0][1].headers.Authorization.slice(7));
    });
  });

  describe('getAllSince', () => {
    const mk = (id, updated) => ({ node_id: `N${id}`, id, updated_at: updated });
    const ts = (n) => new Date(Date.parse('2026-12-18T00:00:00Z') + n * 1000).toISOString();
    const tokenRes = () => res(201, { token: 't', expires_at: expiresIn(3600) });
    const urlOf = (i) => new URL(fetchImpl.mock.calls[i][0]);

    // Serves `data` (sorted by updated asc) like GitHub: filter by since, then page.
    function serve(getData) {
      fetchImpl.mockImplementation(async (url) => {
        if (url.includes('access_tokens')) return tokenRes();
        const u = new URL(url);
        const since = u.searchParams.get('since');
        const page = Number(u.searchParams.get('page') || 1);
        const rows = getData().filter((r) => !since || r.updated_at >= since);
        return res(200, rows.slice((page - 1) * 100, page * 100));
      });
    }

    it('pages by cursor and loses nothing when a page-1 item is edited between requests', async () => {
      let data = Array.from({ length: 150 }, (_, i) => mk(i, ts(i)));
      let calls = 0;
      serve(() => data);
      const orig = fetchImpl.getMockImplementation();
      fetchImpl.mockImplementation(async (url, init) => {
        const r = await orig(url, init);
        if (!url.includes('access_tokens') && ++calls === 1) {
          // item 0 is edited after page 1 was served: it moves to the end
          data = [...data.slice(1), mk(0, ts(1000))];
        }
        return r;
      });
      const out = await make().getAllSince('/issues', { since: ts(0) });
      expect(new Set(out.map((r) => r.node_id)).size).toBe(150);
      expect(out.find((r) => r.node_id === 'N0').updated_at).toBe(ts(1000)); // newest copy wins
    });

    it('loses nothing when a page-1 item is deleted between requests', async () => {
      let data = Array.from({ length: 150 }, (_, i) => mk(i, ts(i)));
      let calls = 0;
      serve(() => data);
      const orig = fetchImpl.getMockImplementation();
      fetchImpl.mockImplementation(async (url, init) => {
        const r = await orig(url, init);
        if (!url.includes('access_tokens') && ++calls === 1) data = data.slice(1);
        return r;
      });
      const out = await make().getAllSince('/issues', { since: ts(0) });
      // item 100 would have shifted onto page 1 and been skipped by page numbers
      expect(out.map((r) => r.node_id)).toContain('N100');
      expect(out).toHaveLength(150);
    });

    it('uses page numbers for more than 100 items sharing one timestamp, then carries on by cursor', async () => {
      const data = [
        ...Array.from({ length: 250 }, (_, i) => mk(i, ts(5))),
        ...Array.from({ length: 10 }, (_, i) => mk(1000 + i, ts(9))),
      ];
      serve(() => data);
      const out = await make().getAllSince('/issues', { since: ts(5) });
      expect(out).toHaveLength(260);
    });

    it('throws at the request cap', async () => {
      // a window that never ends: every request returns 100 fresh items
      let n = 0;
      fetchImpl.mockImplementation(async (url) => {
        if (url.includes('access_tokens')) return tokenRes();
        return res(200, Array.from({ length: 100 }, () => mk(n++, ts(n))));
      });
      await expect(make().getAllSince('/issues', { since: ts(0) })).rejects.toThrow(/more than/);
      expect(fetchImpl.mock.calls.length).toBeLessThanOrEqual(101);
    });

    it('sends the cursor as since and no page number on the first request', async () => {
      serve(() => []);
      await make().getAllSince('/issues', { since: ts(0), state: 'all' });
      expect(urlOf(1).searchParams.get('since')).toBe(ts(0));
    });
  });
});
