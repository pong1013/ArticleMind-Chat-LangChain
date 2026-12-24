import { act, fireEvent, render, screen } from '@testing-library/react';
import App from './App';
import KnowledgeSettings from './KnowledgeSettings';

jest.mock('@react-oauth/google', () => ({
  GoogleOAuthProvider: ({ children }) => children,
  GoogleLogin: ({ onError }) => <button onClick={onError}>Sign in with Google</button>,
}));

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  global.fetch = jest.fn();
});

afterEach(() => {
  jest.restoreAllMocks();
});

const response = (body) => Promise.resolve({ ok: true, json: async () => body });

test('shows setup to the first administrator on the home page', async () => {
  fetch.mockImplementation(() => response({ initialized: false, authenticated: false, role: null }));
  render(<App />);
  expect(await screen.findByRole('heading', { name: /create your administrator/i })).toBeInTheDocument();
  expect(screen.getByLabelText(/setup code/i)).toBeInTheDocument();
});

test('requires server-authenticated administrator for the admin page', async () => {
  window.history.replaceState({}, '', '/admin');
  localStorage.setItem('token', 'untrusted');
  fetch.mockImplementation(() => response({ initialized: true, authenticated: false, role: null }));
  render(<App />);
  expect(await screen.findByRole('heading', { name: /administrator sign in/i })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: /ownchat administration/i })).not.toBeInTheDocument();
});

test('shows the admin workspace only with a server-authenticated administrator', async () => {
  window.history.replaceState({}, '', '/admin');
  fetch.mockImplementation(() => response({ initialized: true, authenticated: true, role: 'admin' }));
  render(<App />);
  expect(await screen.findByRole('heading', { name: /ownchat administration/i })).toBeInTheDocument();
});

test('administrator sees explained registration choices', async () => {
  fetch.mockImplementation(path => response(path === '/api/admin/registration'
    ? { mode: 'closed', emails: [], domains: [] }
    : { initialized: true, authenticated: true, role: 'admin' }));
  render(<App />);
  expect(await screen.findByRole('radio', { name: /public registration/i })).toBeInTheDocument();
  expect(screen.getByRole('radio', { name: /restricted registration/i })).toBeInTheDocument();
  expect(screen.getByRole('radio', { name: /closed registration/i })).toBeChecked();
});


test('restricted registration offers Google only and explains existing password login', async () => {
  window.history.replaceState({}, '', '/register');
  fetch.mockImplementation(() => response({ initialized: true, authenticated: false, signup_mode: 'restricted', google_client_id: 'test-client' }));
  render(<App />);
  const google = await screen.findByRole('button', { name: /sign in with google/i });
  expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
  expect(screen.getByText(/existing accounts can still sign in with their password/i)).toBeInTheDocument();
  fireEvent.click(google);
  expect(screen.getByRole('alert')).toHaveTextContent(/google sign-in failed/i);
});

test('administrator configures chat and embedding independently with recommended templates', async () => {
  const models = {
    chat: null, embedding: null,
    providers: {
      chat: [{ id: 'google', label: 'Google Gemini', key_required: true, parameters: ['temperature'] }],
      embedding: [{ id: 'google', label: 'Google Gemini', key_required: true, parameters: ['dimensions'] }],
    },
    templates: [{ id: 'gemini-free', label: 'Gemini free starter', description: 'Free-tier starter',
      chat: { provider: 'google', model: 'gemini-3.5-flash-lite' },
      embedding: { provider: 'google', model: 'gemini-embedding-001' } }],
  };
  fetch.mockImplementation((path, options) => {
    if (path === '/api/admin/models' && options?.method === 'POST') {
      return response({ ...models, chat: { provider: 'google', model: 'gemini-3.5-flash-lite', api_key_set: true, parameters: {} } });
    }
    if (path === '/api/admin/models/test') return response({ ok: true });
    if (path === '/api/admin/models') return response(models);
    if (path === '/api/admin/registration') return response({ mode: 'closed', emails: [], domains: [] });
    return response({ initialized: true, authenticated: true, role: 'admin' });
  });
  render(<App />);
  fireEvent.click(await screen.findByRole('button', { name: /gemini free starter/i }));
  expect(screen.getByLabelText('Chat model ID')).toHaveValue('gemini-3.5-flash-lite');
  expect(screen.getByLabelText('Embedding model ID')).toHaveValue('gemini-embedding-001');
  fireEvent.change(screen.getByLabelText('Chat model API key'), { target: { value: 'dummy-key' } });
  fireEvent.click(screen.getByRole('button', { name: 'Test chat model' }));
  expect(await screen.findByText('Chat model connection successful.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Save chat model' }));
  expect(await screen.findByText('Chat model saved.')).toBeInTheDocument();
  expect(screen.getByLabelText('Chat model API key')).toHaveValue('');
  expect(screen.getByLabelText('Embedding model ID')).toHaveValue('gemini-embedding-001');
});


test('out-of-order model saves preserve both credentials and disable templates until requests finish', async () => {
  const models = {
    chat: null, embedding: null,
    providers: {
      chat: [{ id: 'google', label: 'Google Gemini', key_required: true, parameters: ['temperature'] }],
      embedding: [{ id: 'google', label: 'Google Gemini', key_required: true, parameters: ['dimensions'] }],
    },
    templates: [{ id: 'gemini-free', label: 'Gemini free starter', description: 'Free-tier starter',
      chat: { provider: 'google', model: 'gemini-3.5-flash-lite' },
      embedding: { provider: 'google', model: 'gemini-embedding-001' } }],
  };
  const pending = {};
  fetch.mockImplementation((path, options) => {
    if (path === '/api/admin/models' && options?.method === 'POST') {
      return new Promise(resolve => { pending[JSON.parse(options.body).kind] = resolve; });
    }
    if (path === '/api/admin/models/test') return new Promise(resolve => { pending.test = resolve; });
    if (path === '/api/admin/models') return response(models);
    if (path === '/api/admin/registration') return response({ mode: 'closed', emails: [], domains: [] });
    return response({ initialized: true, authenticated: true, role: 'admin' });
  });
  render(<App />);
  const template = await screen.findByRole('button', { name: /gemini free starter/i });
  fireEvent.click(template);
  fireEvent.change(screen.getByLabelText('Chat model API key'), { target: { value: 'dummy-chat-key' } });
  fireEvent.change(screen.getByLabelText('Embedding model API key'), { target: { value: 'dummy-embedding-key' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save chat model' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save embedding model' }));
  expect(template).toBeDisabled();
  await act(async () => pending.embedding(await response({ ...models, embedding: {
    provider: 'google', model: 'gemini-embedding-001', api_key_set: true, parameters: {},
  } })));
  expect(template).toBeDisabled();
  await act(async () => pending.chat(await response({ ...models, chat: {
    provider: 'google', model: 'gemini-3.5-flash-lite', api_key_set: true, parameters: {},
  } })));
  expect(screen.getByLabelText('Chat model API key')).toHaveAttribute('placeholder', 'Saved — leave blank to keep');
  expect(screen.getByLabelText('Embedding model API key')).toHaveAttribute('placeholder', 'Saved — leave blank to keep');
  expect(template).toBeEnabled();
  fireEvent.click(template);
  expect(screen.queryByText('Chat model saved.')).not.toBeInTheDocument();
  expect(screen.queryByText('Embedding model saved.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Test chat model' }));
  expect(template).toBeDisabled();
  await act(async () => pending.test(await response({ ok: true })));
  expect(template).toBeEnabled();
  expect(await screen.findByText('Chat model connection successful.')).toBeInTheDocument();
  fireEvent.click(template);
  expect(screen.queryByText('Chat model connection successful.')).not.toBeInTheDocument();
});

test('administrator adds a knowledge source and retries failed setup', async () => {
  const source = { id: 1, name: 'notes.txt', kind: 'file', size: 5 };
  const failed = { status: 'failed', stage: 'embedding', progress: 40, error: 'Setup failed during embedding.', active_version: 1 };
  let sources = [];
  let setup = failed;
  fetch.mockImplementation((path, options) => {
    if (path === '/api/admin/knowledge/files') {
      sources = [source];
      return response(source);
    }
    if (path === '/api/admin/knowledge/setup' && options?.method === 'POST') {
      setup = { status: 'ready', stage: 'ready', progress: 100, error: null, active_version: 2 };
      return response(setup);
    }
    if (path === '/api/admin/knowledge') return response({ sources, setup });
    if (path === '/api/admin/registration') return response({ mode: 'closed', emails: [], domains: [] });
    return response({ initialized: true, authenticated: true, role: 'admin' });
  });
  render(<App />);
  expect(await screen.findByText(/setup failed during embedding/i)).toBeInTheDocument();
  expect(screen.getByText(/active version 1/i)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Knowledge file'), { target: { files: [new File(['notes'], 'notes.txt')] } });
  fireEvent.click(screen.getByRole('button', { name: 'Add file' }));
  expect(await screen.findByText('notes.txt')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry setup' }));
  expect(await screen.findByText(/active version 2/i)).toBeInTheDocument();
  expect(screen.getByRole('progressbar')).toHaveValue(100);
});


test('a failed Knowledge Base preview does not display the previous answer', async () => {
  const setup = { status: 'ready', stage: 'ready', progress: 100, error: null, active_version: 1 };
  fetch.mockImplementation((path, options) => {
    if (path === '/api/admin/knowledge/test') {
      if (JSON.parse(options.body).question === 'First question') {
        return response({ answer: 'First answer', active_version: 1, sources: ['notes.txt'] });
      }
      return Promise.resolve({ ok: false, json: async () => ({ detail: 'Preview failed.' }) });
    }
    return response({ sources: [], setup });
  });
  render(<KnowledgeSettings />);
  const question = await screen.findByLabelText('Test question');
  fireEvent.change(question, { target: { value: 'First question' } });
  fireEvent.click(screen.getByRole('button', { name: 'Test active Knowledge Base' }));
  expect(await screen.findByText('First answer')).toBeInTheDocument();
  fireEvent.change(question, { target: { value: 'Second question' } });
  fireEvent.click(screen.getByRole('button', { name: 'Test active Knowledge Base' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Preview failed.');
  expect(screen.queryByText('First answer')).not.toBeInTheDocument();
});


test('successful setup polling preserves a preview error', async () => {
  jest.useFakeTimers();
  try {
    const running = { status: 'running', stage: 'embedding', progress: 40, error: null, active_version: 1 };
    fetch.mockImplementation(path => {
      if (path === '/api/admin/knowledge/setup') return response({ ...running, progress: 65 });
      if (path === '/api/admin/knowledge/test') {
        return Promise.resolve({ ok: false, json: async () => ({ detail: 'Preview unavailable.' }) });
      }
      return response({ sources: [], setup: running });
    });
    render(<KnowledgeSettings />);
    fireEvent.change(await screen.findByLabelText('Test question'), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Test active Knowledge Base' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Preview unavailable.');
    await act(async () => jest.advanceTimersByTime(750));
    expect(screen.getByRole('progressbar')).toHaveValue(65);
    expect(screen.getByRole('alert')).toHaveTextContent('Preview unavailable.');
  } finally {
    jest.useRealTimers();
  }
});

test('visitors see the configured chat and remaining daily questions', async () => {
  window.history.replaceState({}, '', '/chat');
  const status = { name: 'Career AI', avatar: '', description: 'Ask about my work',
    welcome: 'Welcome!', access_mode: 'public', ready: true, authenticated: false,
    can_ask: true, remaining_user: 3, remaining_global: 20, signup_mode: 'public', history: [] };
  fetch.mockImplementation((path, options) => {
    if (path === '/api/chat/ask' && options?.method === 'POST') {
      expect(JSON.parse(options.body)).toEqual({ question: 'What is your role?' });
      return response({ answer: 'Data engineer', sources: ['resume.txt'], remaining_user: 2, remaining_global: 19 });
    }
    return response(status);
  });
  render(<App />);
  expect(await screen.findByRole('heading', { name: 'Career AI' })).toBeInTheDocument();
  expect(screen.getByText('Welcome!')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'What is your role?' } });
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
  expect(await screen.findByText('Data engineer')).toBeInTheDocument();
  expect(screen.getByText(/2 personal questions remaining/i)).toBeInTheDocument();
  expect(screen.getByText('resume.txt')).toBeInTheDocument();
});

test('a failed chat question waits for quota refresh before allowing another ask', async () => {
  window.history.replaceState({}, '', '/chat');
  const status = { name: 'Career AI', avatar: '', description: '', welcome: 'Welcome!',
    access_mode: 'public', ready: true, authenticated: false, can_ask: true,
    remaining_user: 2, remaining_global: 5, signup_mode: 'public', history: [] };
  let resolveRefresh;
  let calls = 0;
  fetch.mockImplementation(path => {
    if (path === '/api/chat/ask') return Promise.resolve({ ok: false, json: async () => ({ detail: 'Provider failed.' }) });
    if (++calls === 1) return response(status);
    return new Promise(resolve => { resolveRefresh = resolve; });
  });
  render(<App />);
  fireEvent.change(await screen.findByLabelText('Your question'), { target: { value: 'Question' } });
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Provider failed.');
  expect(screen.getByRole('button', { name: 'Thinking…' })).toBeDisabled();
  await act(async () => resolveRefresh(await response({ ...status, remaining_user: 1 })));
  expect(await screen.findByRole('button', { name: 'Ask' })).toBeEnabled();
  expect(screen.getByText('1 personal questions remaining')).toBeInTheDocument();
});

test('limited visitors see sign-in guidance instead of an arbitrary question form', async () => {
  window.history.replaceState({}, '', '/chat');
  fetch.mockImplementation(() => response({ name: 'Career AI', ready: true, authenticated: false,
    access_mode: 'limited', can_ask: false, signup_mode: 'public', history: [] }));
  render(<App />);
  expect(await screen.findByText(/sign in to ask your own questions/i)).toBeInTheDocument();
  expect(screen.queryByLabelText('Your question')).not.toBeInTheDocument();
});
