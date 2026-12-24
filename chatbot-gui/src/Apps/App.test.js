import { render, screen } from '@testing-library/react';
import App from './App';

jest.mock('../views/ChatBot/ChatBot', () => () => <h1>Legacy chat</h1>);
jest.mock('@react-oauth/google', () => ({
  GoogleOAuthProvider: ({ children }) => children,
  GoogleLogin: () => <button>Sign in with Google</button>,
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
