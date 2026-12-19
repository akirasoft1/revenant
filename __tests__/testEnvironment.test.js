// The suite must give the same result on a fresh checkout as on a developer's
// machine: 10 files used to pass only where a real .env was present.
const fs = require('fs');
const path = require('path');

test('tests never load .env and never see real credentials', () => {
  expect(jest.isMockFunction(require('dotenv').config)).toBe(true);
  expect(process.env.OPENAI_API_KEY).toBe('test-openai-key');
  expect(process.env.DISCORD_TOKEN).toBe('test-discord-token');
  expect(process.env.MONGO_URI).toBe('mongodb://127.0.0.1:1/test');
});

describe('CI workflow', () => {
  const read = (...p) => fs.readFileSync(path.join(__dirname, '..', ...p), 'utf8');
  const workflow = read('.github', 'workflows', 'ci.yml');

  test('runs untrusted PR code without secrets or write access', () => {
    expect(workflow).not.toMatch(/pull_request_target|workflow_run/);
    expect(workflow).not.toMatch(/secrets\s*[.[]/);
    expect(workflow).toMatch(/^permissions:\n {2}contents: read\n\n\S/m);
    expect(workflow.match(/permissions:/g)).toHaveLength(1);
  });

  test('pins every action to a full commit SHA', () => {
    const uses = [...workflow.matchAll(/uses:\s*(\S+)/g)].map((m) => m[1]);
    expect(uses.length).toBeGreaterThan(0);
    for (const u of uses) expect(u).toMatch(/@[0-9a-f]{40}$/);
  });

  test('uses the same Node and Python versions as the images', () => {
    const node = read('Dockerfile').match(/^FROM node:(\d+)/m)[1];
    expect(workflow).toContain(`node-version: '${node}'`);
    for (const dir of ['agent-sidecar', 'voice-sidecar', 'sc-knowledge']) {
      const python = read(dir, 'Dockerfile').match(/^FROM python:([\d.]+)/m)[1];
      expect(workflow).toContain(`python-version: '${python}'`);
      expect(workflow).toContain(`- ${dir}`);
    }
  });
});
