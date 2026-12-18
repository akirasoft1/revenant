const { buildSandboxRunBlock, MAX_RUNS } = require('../../utils/sandboxRunRecords');

const reply = (ids, content = 'Fair, microbox. I built it and 6/6 tests passed.') => ({ isBot: true, content, executionIds: ids });
const run = (id, over = {}) => ({ execution_id: id, language: 'python', exit_code: 0, stdout: '', stderr: 'Ran 6 tests in 0.009s\n\nOK\n', ...over });

describe('buildSandboxRunBlock', () => {
  test('empty when no bot reply in the window ran code', () => {
    expect(buildSandboxRunBlock([{ isBot: true, content: 'hi' }, { isBot: false, content: 'x', executionIds: ['e'] }], [])).toBe('');
  });

  test('ties each run and its outcome to the reply it belongs to', () => {
    const block = buildSandboxRunBlock([reply(['e1', 'e2'])], [run('e1', { exit_code: 1, stderr: 'boom' }), run('e2')]);
    expect(block).toContain('## Sandbox run records');
    expect(block).toContain('Fair, microbox.');
    expect(block).toMatch(/e1: python, exit 1[\s\S]*boom[\s\S]*e2: python, exit 0[\s\S]*Ran 6 tests/);
  });

  test('a run whose record is missing is still reported as having happened', () => {
    const block = buildSandboxRunBlock([reply(['e1'])], []);
    expect(block).toMatch(/e1: ran, but its code and output were not kept/);
  });

  test('demoted runs say the code is gone', () => {
    expect(buildSandboxRunBlock([reply(['e1'])], [run('e1', { demoted_at: new Date() })])).toMatch(/code no longer kept/);
  });

  test('reports orchestrator failures and timeouts', () => {
    const block = buildSandboxRunBlock([reply(['e1', 'e2'])], [
      run('e1', { exit_code: -1, orchestrator_error: 'image_pull' }), run('e2', { timed_out: true }),
    ]);
    expect(block).toContain('image_pull');
    expect(block).toContain('timed out');
  });

  test('keeps the tail of long output and only the newest runs, saying what it left out', () => {
    const ids = Array.from({ length: MAX_RUNS + 2 }, (_, i) => `e${i}`);
    const block = buildSandboxRunBlock([reply(ids)], ids.map((id) => run(id, { stderr: `HEAD${'x'.repeat(5000)}TAIL` })));
    expect(block).not.toContain('HEAD');
    expect(block).toContain('TAIL');
    expect(block).not.toContain('- e0:');
    expect(block).toContain(`e${MAX_RUNS + 1}:`);
    expect(block).toContain('2 earlier runs not shown');
  });
});
