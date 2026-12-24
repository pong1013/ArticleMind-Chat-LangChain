import { useEffect, useState } from 'react';
import { BrowserRouter, Link, Navigate, Route, Routes, useNavigate, useLocation } from 'react-router-dom';
import { GoogleOAuthProvider, GoogleLogin } from '@react-oauth/google';
import './App.css';
import ModelSettings from './ModelSettings';
import KnowledgeSettings from './KnowledgeSettings';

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

const registrationChoices = [
  ['public', 'Public registration', 'Anyone can create an account using a password or Google.'],
  ['restricted', 'Restricted registration', 'New accounts require an allowed, verified Google email or domain. Existing password accounts can still sign in.'],
  ['closed', 'Closed registration', 'New accounts cannot register. Existing users can still sign in.'],
];

function RegistrationSettings() {
  const [settings, setSettings] = useState(null);
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    request('/api/admin/registration').then(setSettings).catch(failure => setMessage(failure.message));
  }, []);
  function update(key, value) {
    setSettings(previous => ({ ...previous, [key]: value }));
    setMessage('');
  }
  async function save(event) {
    event.preventDefault();
    setSaving(true);
    try {
      await request('/api/admin/registration', settings);
      setMessage('Registration settings saved.');
    } catch (failure) {
      setMessage(failure.message);
    } finally {
      setSaving(false);
    }
  }
  if (!settings) return <p role="status">{message || 'Loading registration settings…'}</p>;
  return <form onSubmit={save}>
    <fieldset className="registration-options">
      <legend>Who can register?</legend>
      {registrationChoices.map(([mode, title, detail]) =>
        <label className="registration-option" key={mode}>
          <input type="radio" name="registration-mode" value={mode}
            checked={settings.mode === mode} onChange={() => update('mode', mode)} />
          <span><strong>{title}</strong><small>{detail}</small></span>
        </label>)}
    </fieldset>
    {settings.mode === 'restricted' && <>
      <label>Allowed email addresses
        <textarea value={(settings.emails || []).join('\n')} placeholder="person@example.com"
          onChange={event => update('emails', event.target.value.split('\n'))} />
      </label>
      <label>Allowed Google Workspace domains
        <textarea value={(settings.domains || []).join('\n')} placeholder="example.com"
          onChange={event => update('domains', event.target.value.split('\n'))} />
      </label>
    </>}
    {message && <p role="status">{message}</p>}
    <button type="submit" disabled={saving}>Save registration settings</button>
  </form>;
}

function Administrator() {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const registering = pathname === "/register";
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
      const action = status.initialized ? (registering ? 'register' : 'login') : 'setup';
      const session = await request('/api/auth/' + action, payload);
      setStatus(await request('/api/auth/status'));
      setEmail('');
      setPassword('');
      setSetupCode('');
      navigate(session.role === 'admin' ? '/admin' : '/chat');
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

  async function googleSignIn(response) {
    setBusy(true);
    setError('');
    try {
      const payload = { credential: response.credential };
      if (!status.initialized) payload.setup_code = setupCode;
      const session = await request('/api/auth/google', payload);
      setStatus(await request('/api/auth/status'));
      setSetupCode('');
      navigate(session.role === 'admin' ? '/admin' : '/chat');
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setBusy(true);
    setError('');
    try {
      await request('/api/auth/logout', {});
      setStatus(await request('/api/auth/status'));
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
      <section className="ownchat-panel ownchat-admin-panel">
        <h1>OwnChat administration</h1>
        <p>Your administrator account is ready. Configure your AI and knowledge base here as setup becomes available.</p>
        {error && <p role="alert">{error}</p>}
        <ModelSettings request={request} />
        <KnowledgeSettings />
        <RegistrationSettings />
        <button className="ownchat-secondary" onClick={logout} disabled={busy}>Sign out</button>
      </section>
    );
  }

  if (status.authenticated) return <section className="ownchat-panel">
    <h1>Signed in</h1>
    <p>Continue to your chat, or sign out to switch accounts.</p>
    <Link to="/chat">Go to chat</Link>
    <button className="ownchat-secondary" onClick={logout} disabled={busy}>Sign out</button>
  </section>;

  return (
    <section className="ownchat-panel">
      <h1>{status.initialized ? (registering ? 'Create an account' : pathname === '/admin' ? 'Administrator sign in' : 'Sign in') : 'Create your administrator'}</h1>
      <p>{status.initialized
        ? 'Sign in to manage your personal AI.'
        : 'Use the one-time setup code configured during deployment to claim this OwnChat installation.'}</p>
      <form onSubmit={submit}>
        {!status.initialized && (
          <label>Setup code
            <input type="password" required value={setupCode} autoComplete="off" onChange={event => setSetupCode(event.target.value)} />
          </label>
        )}
        {(!registering || status.signup_mode === 'public' || !status.initialized) && <>
        <label>Email
          <input type="email" required value={email} autoComplete="username" onChange={event => setEmail(event.target.value)} />
        </label>
        <label>Password
          <input type="password" required minLength={status.initialized && !registering ? 1 : 8} value={password}
            autoComplete={status.initialized ? 'current-password' : 'new-password'} onChange={event => setPassword(event.target.value)} />
        </label>
        <button type="submit" disabled={busy}>{busy ? 'Please wait…' : status.initialized ? registering ? 'Create account' : 'Sign in' : 'Create administrator'}</button>
        </>}
      </form>
      {error && <p role="alert">{error}</p>}
      {status.google_client_id && (!registering || status.signup_mode !== 'closed') &&
        <div className="google-signin">
          {!status.initialized && !setupCode ? <p>Enter your setup code above to enable Google sign-in.</p>
            : <GoogleOAuthProvider clientId={status.google_client_id}>
              <GoogleLogin onSuccess={googleSignIn} onError={() => setError('Google sign-in failed. Try again.')} />
            </GoogleOAuthProvider>}
        </div>}
      {status.initialized && registering && <Link to="/login">Already have an account? Sign in</Link>}
      {status.initialized && !registering && status.signup_mode !== 'closed' && <Link to="/register">Create an account</Link>}
      {registering && status.signup_mode === 'closed' && <p>New registration is closed.</p>}
      {registering && status.signup_mode === 'restricted' && <p>Register using your allowed Google account. Existing accounts can still sign in with their password.</p>}
    </section>
  );
}

function ChatUnavailable() {
  return (
    <section className="ownchat-panel">
      <h1>Your AI is getting ready</h1>
      <p>The administrator needs to complete setup before visitors can chat.</p>
      <Link to="/login">Sign in</Link> · <Link to="/admin">Administrator access</Link>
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
            <Route path="/register" element={<Administrator />} />
            <Route path="/chat" element={<ChatUnavailable />} />
            <Route path="/chatbot" element={<Navigate to="/chat" replace />} />
            <Route path="*" element={<Navigate to="/admin" replace />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
}
