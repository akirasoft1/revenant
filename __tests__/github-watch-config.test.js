// __tests__/github-watch-config.test.js
describe('githubWatch.enabled', () => {
  const original = process.env.GITHUB_WATCH_ENABLED;
  const load = (value) => {
    jest.resetModules();
    if (value === undefined) delete process.env.GITHUB_WATCH_ENABLED;
    else process.env.GITHUB_WATCH_ENABLED = value;
    return require('../config/config').githubWatch.enabled;
  };
  afterAll(() => {
    if (original === undefined) delete process.env.GITHUB_WATCH_ENABLED;
    else process.env.GITHUB_WATCH_ENABLED = original;
  });

  // The same values agent-sidecar/src/config.py accepts for GITHUB_ISSUES_ENABLED.
  it.each(['true', 'TRUE', '1', 'yes', 'Yes', ' true '])('is on for %j', (v) => expect(load(v)).toBe(true));
  it.each([undefined, '', 'false', '0', 'no', 'on', 'truely'])('is off for %j', (v) => expect(load(v)).toBe(false));
});
