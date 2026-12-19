// Jest uses this in place of the real package in every test, so no test ever
// loads a developer's .env: results don't depend on it, and real credentials
// stay out of test runs.
module.exports = { config: jest.fn(() => ({ parsed: {} })) };
