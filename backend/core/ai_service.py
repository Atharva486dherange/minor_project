"""Shared, bounded AI requests for notes, study mode, and writing tools."""
import os
import time
from functools import lru_cache
from google import genai
from google.genai import types
from backend.config import GEMINI_API_KEY, GEMINI_MODEL


class AIServiceError(Exception):
    pass


@lru_cache(maxsize=1)
def get_client():
    if not GEMINI_API_KEY:
        raise AIServiceError('Configure your Gemini API key before using AI features.')
    return genai.Client(api_key=GEMINI_API_KEY, http_options=types.HttpOptions(
        timeout=30000, retry_options=types.HttpRetryOptions(attempts=1)
    ))


def generate_text(prompt, *, temperature=0.2, schema=None, json_output=False, client=None):
    client = client or get_client()
    models = list(dict.fromkeys(filter(None, [
        GEMINI_MODEL, *os.getenv('GEMINI_FALLBACK_MODELS', 'gemini-flash-lite-latest').split(',')
    ])))[:2]
    configuration = {'temperature': temperature}
    if json_output or schema is not None:
        configuration['response_mime_type'] = 'application/json'
    if schema is not None:
        configuration['response_schema'] = schema
    for model in models:
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model.strip(), contents=prompt,
                    config=types.GenerateContentConfig(**configuration)
                )
                if response.text and response.text.strip():
                    return response.text
                if attempt == 0:
                    continue
            except Exception as error:
                code = str(getattr(error, 'code', getattr(error, 'status_code', '')))
                if code in {'401', '403'}:
                    raise AIServiceError('The AI service rejected the API key or its permissions.') from error
                if code == '404':
                    break
                transient = code in {'408', '429', '500', '502', '503', '504'} or isinstance(error, (TimeoutError, ConnectionError))
                if not transient:
                    raise AIServiceError('The AI request failed. Check the configured model and service connection.') from error
                if attempt == 0:
                    time.sleep(0.5 * (2 ** attempt))
    raise AIServiceError('The AI service is busy or unavailable. Please try again shortly.')
