/**
 * providers/grok.gs — xAI Grok adapter
 *
 * API docs: https://docs.x.ai/api
 * Grok uses an OpenAI-compatible API, so the shape is nearly identical
 * to openai.gs — different base URL and model name.
 * Default model: grok-3 (see GROK_DEFAULT_MODEL below)
 */

var GROK_DEFAULT_MODEL = 'grok-3';
var GROK_API_URL = 'https://api.x.ai/v1/chat/completions';

/**
 * @param {string} apiKey
 * @param {string} prompt
 * @param {{ systemPrompt: string, maxTokens: number, temperature: number }} opts
 * @param {string|null} modelOverride
 * @returns {string}
 */
function callGrok(apiKey, prompt, opts, modelOverride) {
  var model = modelOverride || GROK_DEFAULT_MODEL;

  var messages = [];
  if (opts.systemPrompt) {
    messages.push({ role: 'system', content: opts.systemPrompt });
  }
  messages.push({ role: 'user', content: prompt });

  var payload = {
    model: model,
    messages: messages,
    max_tokens: opts.maxTokens,
    temperature: opts.temperature,
  };

  var response = fetchWithRetry(GROK_API_URL, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      'Authorization': 'Bearer ' + apiKey,
    },
    payload: JSON.stringify(payload),
  }, RETRY_DELAYS_DEFAULT, 'grok', apiKey);

  var data = JSON.parse(response.getContentText());
  var content = data.choices && data.choices[0] && data.choices[0].message && data.choices[0].message.content;
  if (content === null || content === undefined) throw new Error('AI API error (grok): unexpected response shape');
  return content;
}
