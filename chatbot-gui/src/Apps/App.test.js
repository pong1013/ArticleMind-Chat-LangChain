import { fireEvent, render, screen } from '@testing-library/react';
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
