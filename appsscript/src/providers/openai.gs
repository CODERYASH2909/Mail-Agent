/**
 * providers/openai.gs — OpenAI Chat Completions adapter
 *
 * API docs: https://platform.openai.com/docs/api-reference/chat
 * Default model: gpt-4o (see OPENAI_DEFAULT_MODEL below)
 */

var OPENAI_DEFAULT_MODEL = 'gpt-4o';
var OPENAI_API_URL = 'https://api.openai.com/v1/chat/completions';
var OPENAI_NEW_STYLE = /^(o\d|gpt-5)/;

/**
 * @param {string} apiKey
 * @param {string} prompt
 * @param {{ systemPrompt: string, maxTokens: number, temperature: number }} opts
 * @param {string|null} modelOverride
 * @returns {string}
 */
function callOpenAI(apiKey, prompt, opts, modelOverride) {
  var model = modelOverride || OPENAI_DEFAULT_MODEL;

  var messages = [];
  if (opts.systemPrompt) {
    messages.push({ role: 'system', content: opts.systemPrompt });
  }
  messages.push({ role: 'user', content: prompt });

  var payload = {
    model: model,
    messages: messages,
  };
  // Reasoning-style models (o-series, gpt-5) use max_completion_tokens and ignore temperature.
  if (OPENAI_NEW_STYLE.test(model)) {
    payload.max_completion_tokens = opts.maxTokens;
  } else {
    payload.max_tokens = opts.maxTokens;
    payload.temperature = opts.temperature;
  }
  if (opts.jsonMode) payload.response_format = { type: 'json_object' };

  var response = fetchWithRetry(OPENAI_API_URL, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      'Authorization': 'Bearer ' + apiKey,
    },
    payload: JSON.stringify(payload),
  }, RETRY_DELAYS_DEFAULT, 'openai', apiKey);

  var data = JSON.parse(response.getContentText());
  var content = data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content;
  if (content === null || content === undefined) throw new Error('AI API error (openai): unexpected response shape');
  return content;
}
