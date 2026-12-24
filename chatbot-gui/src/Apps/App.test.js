import { act, fireEvent, render, screen } from '@testing-library/react';
import App from './App';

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
