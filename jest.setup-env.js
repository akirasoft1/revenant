// Fixed settings for every test file. config/config.js exits the process when
// the first three are missing and prints a warning for each of the others, which
// some tests count. Plain assignment on purpose: a real value exported in the
// shell must not reach a test.
Object.assign(process.env, {
  DISCORD_TOKEN: 'test-discord-token',
  OPENAI_API_KEY: 'test-openai-key',
  MONGO_URI: 'mongodb://127.0.0.1:1/test',
  OPENAI_BASE_URL: 'https://api.openai.com/v1',
  OPENAI_METHOD: 'completion',
  OPENAI_MODEL: 'gpt-6-luna',
  DEBUG: 'false',
});
