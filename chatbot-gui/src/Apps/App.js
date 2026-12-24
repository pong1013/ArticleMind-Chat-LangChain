import { useEffect, useState } from 'react';
import { BrowserRouter, Link, Navigate, Route, Routes, useNavigate } from 'react-router-dom';
import './App.css';

async function request(path, payload) {
  const options = payload === undefined
    ? { cache: 'no-store' }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) };
  const result = await fetch(path, options);
  const data = await result.json();
  if (!result.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Please check your details and try again.');
  }
  return data;
}

function Administrator() {
  const navigate = useNavigate();
  const [status, setStatus] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [setupCode, setSetupCode] = useState('');

  useEffect(() => {
    let active = true;
    request('/api/auth/status').then(data => {
      if (active) setStatus(data);
    }).catch(() => {
      if (active) setError('OwnChat could not connect to the server. Reload this page to try again.');
    });
    return () => { active = false; };
  }, []);

  async function submit(event) {
    event.preventDefault();
    setError('');
    setBusy(true);
    try {
      const payload = { email, password };
      if (!status.initialized) payload.setup_code = setupCode;
      const action = status.initialized ? 'login' : 'setup';
      await request('/api/auth/' + action, payload);
      setStatus(await request('/api/auth/status'));
      setEmail('');
      setPassword('');
      setSetupCode('');
      navigate('/admin');
    } catch (failure) {
      setError(failure.message || 'Unable to complete authentication.');
      // A different installer may have claimed ownership while this page was open.
      if (!status.initialized) {
        request('/api/auth/status').then(setStatus).catch(() => {});
      }
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setBusy(true);
    setError('');
    try {
      await request('/api/auth/logout', {});
      setStatus({ initialized: true, authenticated: false, role: null });
      navigate('/login');
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  if (!status) return <section className="ownchat-panel">{error
    ? <p role="alert">{error}</p>
    : <p role="status">Connecting to OwnChat…</p>}</section>;

  if (status.authenticated && status.role === 'admin') {
    return (
      <section className="ownchat-panel">
        <h1>OwnChat administration</h1>
        <p>Your administrator account is ready. Configure your AI and knowledge base here as setup becomes available.</p>
        {error && <p role="alert">{error}</p>}
        <button className="ownchat-secondary" onClick={logout} disabled={busy}>Sign out</button>
      </section>
    );
  }

  return (
    <section className="ownchat-panel">
      <h1>{status.initialized ? 'Administrator sign in' : 'Create your administrator'}</h1>
      <p>{status.initialized
        ? 'Sign in to manage your personal AI.'
        : 'Use the one-time setup code configured during deployment to claim this OwnChat installation.'}</p>
      <form onSubmit={submit}>
        {!status.initialized && (
          <label>Setup code
            <input type="password" required value={setupCode} autoComplete="off" onChange={event => setSetupCode(event.target.value)} />
          </label>
        )}
        <label>Email
          <input type="email" required value={email} autoComplete="username" onChange={event => setEmail(event.target.value)} />
        </label>
        <label>Password
          <input type="password" required minLength={status.initialized ? 1 : 8} value={password}
            autoComplete={status.initialized ? 'current-password' : 'new-password'} onChange={event => setPassword(event.target.value)} />
        </label>
        {error && <p role="alert">{error}</p>}
        <button type="submit" disabled={busy}>{busy ? 'Please wait…' : status.initialized ? 'Sign in' : 'Create administrator'}</button>
      </form>
    </section>
  );
}

function ChatUnavailable() {
  return (
    <section className="ownchat-panel">
      <h1>Your AI is getting ready</h1>
      <p>The administrator needs to complete setup before visitors can chat.</p>
      <Link to="/admin">Administrator access</Link>
    </section>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <div className="ownchat-shell">
        <header className="ownchat-brand">
          <Link to="/">OwnChat</Link>
          <p>Create and share your own AI.</p>
        </header>
        <main>
          <Routes>
            <Route path="/" element={<Navigate to="/admin" replace />} />
            <Route path="/admin" element={<Administrator />} />
            <Route path="/login" element={<Administrator />} />
            <Route path="/chat" element={<ChatUnavailable />} />
            <Route path="/chatbot" element={<Navigate to="/chat" replace />} />
            <Route path="*" element={<Navigate to="/admin" replace />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
}
