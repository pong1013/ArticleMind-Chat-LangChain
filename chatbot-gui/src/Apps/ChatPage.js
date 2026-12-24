import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

export default function ChatPage({ request }) {
  const [status, setStatus] = useState(null);
  const [question, setQuestion] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [presetAnswers, setPresetAnswers] = useState([]);
  useEffect(() => {
    let active = true;
    request('/api/chat/status').then(data => { if (active) setStatus(data); })
      .catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [request]);
  async function refreshStatus() {
    try {
      const refreshed = await request('/api/chat/status');
      setStatus(refreshed);
      setPresetAnswers(previous => previous.filter(answer => answer.active_version >= refreshed.active_version));
    } catch {
      // A status refresh is optional once the request outcome is known.
    }
  }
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
      await refreshStatus();
    } finally {
      setBusy(false);
    }
  }
  async function openPreset(preset) {
    if (busy || preset.consumed) return;
    setBusy(true);
    setError('');
    try {
      const result = await request('/api/chat/presets/' + preset.id, {});
      const versionChanged = status.active_version != null && result.active_version !== status.active_version;
      setPresetAnswers(previous => [
        ...previous.filter(answer => answer.active_version === result.active_version && answer.id !== preset.id),
        { ...result, id: preset.id },
      ]);
      if (versionChanged) await refreshStatus();
    } catch (failure) {
      setError(failure.message);
      await refreshStatus();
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
        {(status.authenticated || status.access_mode !== 'login') && !!status.presets?.length &&
          <div className="chat-presets">
            <h2>Preset questions</h2>
            <p>Use each question once per published version without spending your daily live-question allowance.</p>
            <div className="preset-buttons">
              {status.presets.map(preset => {
                const consumed = preset.consumed || presetAnswers.some(answer => answer.id === preset.id);
                return <button key={preset.id} type="button"
                  className="ownchat-secondary" disabled={busy || consumed}
                  onClick={() => openPreset(preset)}>{preset.question}{consumed && ' (used)'}</button>;
              })}
            </div>
          </div>}
        {!!presetAnswers.length && <div className="chat-presets" aria-live="polite">
          {presetAnswers.map(turn => <article key={turn.id} className="chat-turn">
            <p className="chat-question">{turn.question}</p>
            <div className="chat-answer"><p>{turn.answer}</p>
              {!!turn.sources?.length && <div className="chat-sources"><small>Sources</small>
                <ul>{turn.sources.map(source => <li key={source}>{source}</li>)}</ul>
              </div>}
            </div>
          </article>)}
        </div>}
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
