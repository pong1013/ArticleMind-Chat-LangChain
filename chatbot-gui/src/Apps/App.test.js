import { render, screen } from '@testing-library/react';
import App from './App';

jest.mock('../views/ChatBot/ChatBot', () => () => <h1>ChatBot test page</h1>);
jest.mock('@react-oauth/google', () => ({
  GoogleOAuthProvider: ({ children }) => children,
  GoogleLogin: () => <button>Sign in with Google</button>,
}));

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState({}, '', '/');
});

test('redirects the home page to login', () => {
  render(<App />);
  expect(screen.getByRole('heading', { name: /welcome to chien/i })).toBeInTheDocument();
  expect(window.location.pathname).toBe('/login');
});

test('redirects unauthenticated chatbot visitors to login', () => {
  window.history.replaceState({}, '', '/chatbot');
  render(<App />);
  expect(screen.getByText(/please login to continue/i)).toBeInTheDocument();
  expect(window.location.pathname).toBe('/login');
});

test('shows the chatbot route for an authenticated visitor', () => {
  localStorage.setItem('token', 'test-token');
  window.history.replaceState({}, '', '/chatbot');
  render(<App />);
  expect(screen.getByRole('heading', { name: /chatbot test page/i })).toBeInTheDocument();
  expect(window.location.pathname).toBe('/chatbot');
});
