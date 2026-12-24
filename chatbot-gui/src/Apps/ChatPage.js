import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

export default function ChatPage({ request }) {
  const [status, setStatus] = useState(null);
  const [question, setQuestion] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    request('/api/chat/status').then(data => { if (active) setStatus(data); })
      .catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [request]);
  async function ask(event) {
    event.preventDefault();
    const submitted = question.trim();
    if (!submitted || busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await request('/api/chat/ask', { question: submitted });
      setStatus(previous => ({
        ...previous, remaining_user: result.remaining_user, remaining_global: result.remaining_global,
        can_ask: result.remaining_user > 0 && result.remaining_global > 0,
        history: [...(previous.history || []), { question: submitted, answer: result.answer, sources: result.sources || [] }],
      }));
      setQuestion('');
    } catch (failure) {
      setError(failure.message);
      await request('/api/chat/status').then(setStatus).catch(() => {});
    } finally {
      setBusy(false);
    }
  }
  if (!status) return <section className="ownchat-panel">
    {error ? <p role="alert">{error}</p> : <p role="status">Connecting to OwnChat…</p>}
  </section>;
  const needsLogin = !status.authenticated && status.access_mode !== 'public';
  return <section className="ownchat-panel ownchat-chat-panel">
    <header className="chat-heading">
      {status.avatar && <img src={status.avatar} alt="" className="chat-avatar" />}
      <div><h1>{status.name}</h1><p>{status.description}</p></div>
    </header>
    {!status.ready ? <p role="status">The administrator needs to complete setup before visitors can chat.</p>
      : <>
        <p className="chat-welcome">{status.welcome}</p>
        {needsLogin ? <p role="status">{status.access_mode === 'limited'
          ? 'Sign in to ask your own questions.'
          : 'This AI requires you to sign in before asking questions.'}
          {' '}<Link to="/login">Sign in</Link>
          {status.signup_mode !== 'closed' && <> or <Link to="/register">create an account</Link></>}
        </p> : <>
          <div className="chat-remaining" aria-live="polite">
            <small>{status.remaining_user} personal questions remaining</small>
            <small>{status.remaining_global} questions remaining for all visitors today (UTC)</small>
          </div>
          <div className="chat-conversation" aria-live="polite">
            {(status.history || []).map((turn, index) => <article key={index} className="chat-turn">
              <p className="chat-question">{turn.question}</p>
              <div className="chat-answer"><p>{turn.answer}</p>
                {!!turn.sources?.length && <div className="chat-sources"><small>Sources</small>
                  <ul>{turn.sources.map(source => <li key={source}>{source}</li>)}</ul>
                </div>}
              </div>
            </article>)}
          </div>
          {status.can_ask ? <form onSubmit={ask}>
            <label>Your question<textarea value={question} required maxLength={4000} disabled={busy}
              onChange={event => setQuestion(event.target.value)} /></label>
            <button type="submit" disabled={busy || !question.trim()}>{busy ? 'Thinking…' : 'Ask'}</button>
          </form> : <p role="status">Daily question limit reached. Try again tomorrow (UTC).</p>}
        </>}
      </>}
    {error && <p role="alert">{error}</p>}
    <footer className="chat-footer">
      {!status.authenticated && !needsLogin && <Link to="/login">Sign in</Link>}
      <Link to="/admin">Administrator access</Link>
    </footer>
  </section>;
}
