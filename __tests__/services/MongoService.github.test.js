jest.mock('mongodb', () => ({ MongoClient: jest.fn().mockImplementation(() => ({ connect: jest.fn(), db: jest.fn() })) }));
jest.mock('../../logger', () => ({ info: jest.fn(), error: jest.fn(), debug: jest.fn(), warn: jest.fn() }));
jest.mock('../../tracing', () => ({ withSpan: (n, a, fn) => fn({ setAttribute: jest.fn(), setAttributes: jest.fn() }) }));
jest.mock('../../tracing-attributes', () => ({ DB: {}, ERROR: {} }), { virtual: true });

const MongoService = require('../../services/MongoService');

function makeService(colls) {
  const svc = Object.create(MongoService.prototype);
  svc.db = { collection: jest.fn((n) => colls[n]) };
  return svc;
}

describe('MongoService GitHub watcher methods', () => {
  it('reads and saves the watch cursor', async () => {
    const coll = { findOne: jest.fn().mockResolvedValue({ _id: 'cursor', startedAt: 1, since: 2 }), updateOne: jest.fn().mockResolvedValue({}) };
    const svc = makeService({ github_watch_state: coll });
    expect(await svc.getGitHubWatchState()).toEqual({ startedAt: 1, since: 2 });
    await svc.saveGitHubWatchState({ startedAt: 1, since: 3 });
    expect(coll.updateOne).toHaveBeenCalledWith({ _id: 'cursor' }, { $set: { startedAt: 1, since: 3 } }, { upsert: true });
  });

  it('returns null when there is no cursor yet', async () => {
    const svc = makeService({ github_watch_state: { findOne: jest.fn().mockResolvedValue(null) } });
    expect(await svc.getGitHubWatchState()).toBeNull();
  });

  it('checks and records notifications by node id; a duplicate record is not an error', async () => {
    const coll = { findOne: jest.fn().mockResolvedValue({ _id: 1 }), updateOne: jest.fn().mockResolvedValue({}) };
    const svc = makeService({ github_notifications: coll });
    expect(await svc.hasGitHubNotification('I_1')).toBe(true);
    await svc.recordGitHubNotification('I_1', 'https://x');
    expect(coll.updateOne).toHaveBeenCalledWith({ nodeId: 'I_1' }, { $setOnInsert: expect.objectContaining({ nodeId: 'I_1', url: 'https://x', notifiedAt: expect.any(Date) }) }, { upsert: true });
  });

  it('looks up a github_posts row by number', async () => {
    const coll = { findOne: jest.fn().mockResolvedValue({ number: 7, requester_id: '1' }) };
    const svc = makeService({ github_posts: coll });
    expect((await svc.getGitHubPost(7)).requester_id).toBe('1');
    expect(coll.findOne).toHaveBeenCalledWith({ number: 7 });
  });

  it('looks up a github_posts row by request ID', async () => {
    const coll = { findOne: jest.fn().mockResolvedValue({ requester_id: '1' }) };
    const svc = makeService({ github_posts: coll });
    expect((await svc.getGitHubPostByRequestId('abc')).requester_id).toBe('1');
    expect(coll.findOne).toHaveBeenCalledWith({ request_id: 'abc' });
  });

  it('throws when Mongo is not connected or errors', async () => {
    const svc = Object.create(MongoService.prototype);
    svc.db = null;
    await expect(svc.hasGitHubNotification('x')).rejects.toThrow(/not connected/i);
    const bad = makeService({ github_posts: { findOne: jest.fn().mockRejectedValue(new Error('boom')) } });
    await expect(bad.getGitHubPost(1)).rejects.toThrow('boom');
  });
});

describe('MongoService.connect GitHub index', () => {
  it('creates a unique index on the notification node id', async () => {
    const createIndex = jest.fn().mockResolvedValue('ok');
    const svc = Object.create(MongoService.prototype);
    svc.client = { connect: jest.fn().mockResolvedValue(), db: () => ({ collection: jest.fn(() => ({ createIndex })) }) };
    await svc.connect();
    expect(createIndex).toHaveBeenCalledWith({ nodeId: 1 }, { unique: true });
  });
});
