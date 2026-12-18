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
});
