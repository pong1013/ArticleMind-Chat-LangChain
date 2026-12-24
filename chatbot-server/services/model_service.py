"""Persist administrator model settings and construct isolated LangChain clients."""
from contextlib import closing
from importlib import import_module
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sqlite3
from typing import Literal, Optional, Union
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, SecretStr

ModelKind = Literal['chat', 'embedding']
Number = Union[StrictInt, StrictFloat]

# The registry is intentionally restricted to vetted provider integrations.
# An optional integration appears in the UI when its package is installed.
PROVIDERS = {
    'openai': {'label': 'OpenAI', 'module': 'langchain_openai', 'chat': 'ChatOpenAI',
               'embedding': 'OpenAIEmbeddings', 'key_required': True, 'dimensions': True,
               'default_url': 'https://api.openai.com/v1'},
    'google': {'label': 'Google Gemini', 'module': 'langchain_google_genai', 'chat': 'ChatGoogleGenerativeAI',
               'embedding': 'GoogleGenerativeAIEmbeddings', 'key_required': True, 'dimensions': True,
               'default_url': 'https://generativelanguage.googleapis.com'},
    'anthropic': {'label': 'Anthropic', 'module': 'langchain_anthropic', 'chat': 'ChatAnthropic',
                  'key_required': True, 'default_url': 'https://api.anthropic.com'},
    'groq': {'label': 'Groq', 'module': 'langchain_groq', 'chat': 'ChatGroq', 'key_required': True,
             'default_url': 'https://api.groq.com/openai/v1'},
    'openrouter': {'label': 'OpenRouter', 'module': 'langchain_openai', 'chat': 'ChatOpenAI',
                   'key_required': True, 'default_url': 'https://openrouter.ai/api/v1'},
    'ollama': {'label': 'Ollama (local)', 'module': 'langchain_ollama', 'chat': 'ChatOllama',
               'embedding': 'OllamaEmbeddings', 'key_required': False, 'dimensions': True,
               'default_url': 'http://host.docker.internal:11434'},
    'custom': {'label': 'OpenAI-compatible API', 'module': 'langchain_openai', 'chat': 'ChatOpenAI',
               'embedding': 'OpenAIEmbeddings', 'key_required': False, 'dimensions': True,
               'url_required': True},
    'mistralai': {'label': 'Mistral AI (optional integration)', 'module': 'langchain_mistralai',
                  'chat': 'ChatMistralAI', 'embedding': 'MistralAIEmbeddings', 'key_required': True,
                  'optional': True, 'default_url': 'https://api.mistral.ai/v1'},
    'cohere': {'label': 'Cohere (optional integration)', 'module': 'langchain_cohere',
               'chat': 'ChatCohere', 'embedding': 'CohereEmbeddings', 'key_required': True,
               'optional': True, 'default_url': 'https://api.cohere.com', 'max_tokens': False},
}

TEMPLATES = [
    {'id': 'gemini-free', 'label': 'Google Gemini — free-tier starter',
     'description': 'A simple cloud configuration for both chat and embeddings. Free pricing and limits depend on your account and model. Create an API key in Google AI Studio.',
     'chat': {'provider': 'google', 'model': 'gemini-3.5-flash-lite'},
     'embedding': {'provider': 'google', 'model': 'gemini-embedding-001'}},
    {'id': 'groq-fast', 'label': 'Groq — fast chat',
     'description': 'Hosted low-latency chat with free-plan limits. Configure an embedding model independently.',
     'chat': {'provider': 'groq', 'model': 'qwen/qwen3.8-27b'}},
    {'id': 'openrouter-free', 'label': 'OpenRouter — free model router',
     'description': 'Routes to available free chat models subject to daily and per-minute limits. Configure an embedding model independently.',
     'chat': {'provider': 'openrouter', 'model': 'openrouter/free'}},
    {'id': 'ollama-local', 'label': 'Ollama — local and private',
     'description': 'Runs models on your own machine without cloud API charges. Requires a running Ollama server and downloaded models.',
     'chat': {'provider': 'ollama', 'model': 'llama3.2', 'base_url': 'http://host.docker.internal:11434'},
     'embedding': {'provider': 'ollama', 'model': 'nomic-embed-text', 'base_url': 'http://host.docker.internal:11434'}},
    {'id': 'custom-provider', 'label': 'Custom OpenAI-compatible server',
     'description': 'Enter the server URL and model ID for another OpenAI-compatible chat or embedding endpoint.',
     'chat': {'provider': 'custom', 'model': ''}, 'embedding': {'provider': 'custom', 'model': ''}},
]


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=256)
    base_url: Optional[str] = Field(default=None, max_length=2048)
    api_key: Optional[SecretStr] = Field(default=None, max_length=4096)
    parameters: dict[str, Number] = Field(default_factory=dict, max_length=8)


class ModelRequest(ModelConfig):
    kind: ModelKind


def supported_providers(kind):
    return {name: details for name, details in PROVIDERS.items()
            if kind in details and (not details.get('optional') or find_spec(details['module']) is not None)}


def supported_parameters(kind, provider):
    if kind == 'chat':
        parameters = ['temperature', 'max_tokens', 'timeout']
        if not provider.get('max_tokens', True):
            parameters.remove('max_tokens')
        return parameters
    return ['dimensions'] if provider.get('dimensions') else []


def provider_metadata(kind):
    return [{
        'id': name, 'label': details['label'], 'key_required': details['key_required'],
        'url_required': details.get('url_required', False), 'default_url': details.get('default_url', ''),
        'parameters': supported_parameters(kind, details),
    } for name, details in supported_providers(kind).items()]


def validate_config(kind, config, previous=None):
    provider = supported_providers(kind).get(config.provider)
    if provider is None:
        raise ValueError('Select an available provider for this model type.')
    model = config.model.strip()
    if not model or any(ord(char) < 32 for char in model):
        raise ValueError('Enter a valid model ID.')
    url = config.base_url.strip().rstrip('/') if config.base_url else None
    url = url or provider.get('default_url')
    if url:
        try:
            parsed = urlsplit(url)
            if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username is not None or parsed.password is not None
                    or parsed.query or parsed.fragment or any(char.isspace() for char in url)):
                raise ValueError
            # Reject invalid ports and host syntax early.
            _ = parsed.port
        except ValueError:
            raise ValueError('Enter a valid HTTP or HTTPS base URL without credentials, query or fragment.') from None
    if provider.get('url_required') and not url:
        raise ValueError('A base URL is required for this provider.')
    key = config.api_key
    if key is None and previous and previous.provider == config.provider and previous.base_url == url:
        key = previous.api_key
    key_value = key.get_secret_value().strip() if key else ''
    if provider['key_required'] and not key_value:
        raise ValueError('An API key is required for this provider.')
    if key_value and any(ord(char) < 33 for char in key_value):
        raise ValueError('Enter a valid API key.')
    # Only typed, bounded scalar settings are allowed; no runtime import paths or transport overrides.
    allowed = supported_parameters(kind, provider)
    limits = {'temperature': (0, 2), 'max_tokens': (1, 65536), 'timeout': (1, 120), 'dimensions': (1, 32768)}
    for name, value in config.parameters.items():
        if name not in allowed:
            raise ValueError('An advanced parameter is unsupported for this model.')
        minimum, maximum = limits[name]
        if name == 'temperature' and config.provider in ('anthropic', 'groq', 'mistralai'):
            maximum = 1
        if not minimum <= value <= maximum:
            raise ValueError('An advanced parameter is outside its allowed range.')
        if name in ('max_tokens', 'dimensions') and not isinstance(value, int):
            raise ValueError('Token limits and dimensions must be whole numbers.')
    return ModelConfig(provider=config.provider, model=model, base_url=url,
                       api_key=SecretStr(key_value) if key_value else None, parameters=config.parameters)


class ModelStore:
    """A separate SQLite file keeps persisted API keys readable only by the process owner."""

    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / 'models.sqlite3'
        # Create with restrictive permissions before SQLite writes any credential bytes.
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        os.chmod(self.path, 0o600)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS model_settings (kind TEXT PRIMARY KEY, config TEXT NOT NULL)')

    @staticmethod
    def _read(db, kind):
        row = db.execute('SELECT config FROM model_settings WHERE kind=?', (kind,)).fetchone()
        return ModelConfig.model_validate_json(row[0]) if row else None

    def get(self, kind):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            return self._read(db, kind)

    def pair(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('BEGIN')
            return self._read(db, 'chat'), self._read(db, 'embedding')

    def save(self, kind, request):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            config = validate_config(kind, request, self._read(db, kind))
            values = config.model_dump(exclude={'api_key'})
            values['api_key'] = config.api_key.get_secret_value() if config.api_key else None
            db.execute('INSERT OR REPLACE INTO model_settings VALUES (?, ?)', (kind, json.dumps(values)))
        return config

    def public_settings(self):
        def masked(config):
            if config is None:
                return None
            return dict(config.model_dump(exclude={'api_key'}), api_key_set=bool(config.api_key))
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            return {
                'chat': masked(self._read(db, 'chat')),
                'embedding': masked(self._read(db, 'embedding')),
                'templates': TEMPLATES,
                'providers': {kind: provider_metadata(kind) for kind in ('chat', 'embedding')},
            }


def create_model(kind, config):
    """Build the selected model only on demand. Never load an arbitrary class from a request."""
    provider = supported_providers(kind).get(config.provider)
    if provider is None:
        raise ValueError('Provider is not available for this model type.')
    constructor = getattr(import_module(provider['module']), provider[kind])
    options = {'model': config.model}
    parameters = dict(config.parameters)
    timeout = parameters.pop('timeout', 30)
    key = config.api_key.get_secret_value() if config.api_key else None
    name = config.provider
    if config.base_url:
        options['endpoint' if name == 'mistralai' else 'base_url'] = config.base_url
    if name == 'ollama':
        options['client_kwargs'] = {'timeout': timeout}
        if key:
            options['client_kwargs']['headers'] = {'Authorization': 'Bearer ' + key}
        if kind == 'chat' and 'max_tokens' in parameters:
            parameters['num_predict'] = parameters.pop('max_tokens')
    else:
        options['api_key'] = key if key else 'not-required'
        if name == 'google':
            options['vertexai'] = False
            if kind == 'embedding':
                options['client_args'] = {'timeout': timeout}
                if 'dimensions' in parameters:
                    parameters['output_dimensionality'] = parameters.pop('dimensions')
            else:
                options['timeout'] = timeout
                options['max_retries'] = 0
        elif name == 'cohere':
            options['timeout_seconds' if kind == 'chat' else 'request_timeout'] = timeout
        else:
            options['timeout'] = timeout
            options['max_retries'] = 0
            if name == 'mistralai':
                options['timeout'] = int(timeout)
            if name == 'custom' and kind == 'embedding':
                options['check_embedding_ctx_length'] = False
    options.update(parameters)
    return constructor(**options)


def test_connection(kind, config):
    model = create_model(kind, config)
    if kind == 'chat':
        model.invoke('Reply with OK.')
    else:
        vector = model.embed_query('OwnChat connection test')
        if not vector:
            raise ValueError('Embedding response was empty.')
