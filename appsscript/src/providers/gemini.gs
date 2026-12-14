/**
 * providers/gemini.gs — Google Gemini adapter
 *
 * API docs: https://ai.google.dev/api/generate-content
 * Uses API key auth (no OAuth required).
 * Default model: gemini-3.5-flash-lite
 *
 * Free tier limits: ~10 RPM, low daily quota.
 * Retries automatically on 429 (rate limit) and 503 (overload).
 */

var GEMINI_DEFAULT_MODEL = 'gemini-3.5-flash-lite';
var GEMINI_API_BASE = 'https://generativelanguage.googleapis.com/v1beta/models/';

/**
 * @param {string} apiKey
 * @param {string} prompt
 * @param {{ systemPrompt: string, maxTokens: number, temperature: number }} opts
 * @param {string|null} modelOverride
 * @returns {string}
 */
function callGemini(apiKey, prompt, opts, modelOverride) {
  var model = modelOverride || GEMINI_DEFAULT_MODEL;
  // The key travels in a header, never in the URL (URLs end up in logs).
  var url = GEMINI_API_BASE + model + ':generateContent';

  var generationConfig = {
    maxOutputTokens: opts.maxTokens,
    temperature: opts.temperature,
  };
  if (opts.jsonMode) generationConfig.responseMimeType = 'application/json';
  // Gemini 2.5 Flash "thinking" tokens count against maxOutputTokens and can truncate the JSON.
  // Gemini 3.5+ Flash-Lite defaults to minimal thinking and rejects thinkingBudget.
  if (model.indexOf('2.5') !== -1 && model.indexOf('flash') !== -1) {
    generationConfig.thinkingConfig = { thinkingBudget: 0 };
  }

  var payload = {
    contents: [
      { parts: [{ text: prompt }] }
    ],
    generationConfig: generationConfig,
  };

  if (opts.systemPrompt) {
    payload.systemInstruction = {
      parts: [{ text: opts.systemPrompt }]
    };
  }

  // Retries on 429/5xx/network errors with the original 15s → 30s → 60s back-off.
  var response = fetchWithRetry(url, {
    method: 'post',
    contentType: 'application/json',
    headers: { 'x-goog-api-key': apiKey },
    payload: JSON.stringify(payload),
  }, RETRY_DELAYS_GEMINI, 'gemini', apiKey);

  var data = JSON.parse(response.getContentText());
  var parts = data.candidates && data.candidates[0] && data.candidates[0].content && data.candidates[0].content.parts;
  var text = (parts || []).map(function(p) { return p.text || ''; }).join('');
  if (!text) throw new Error('AI API error (gemini): unexpected response shape');
  return text;
}
