import { useEffect, useState } from 'react';
import PresetSettings from './PresetSettings';

const root = '/api/admin/knowledge';
const stages = {
  idle: 'Waiting to start', connection: 'Checking model connections', parsing: 'Reading and splitting sources',
  embedding: 'Creating embeddings', indexing: 'Building the searchable index', test: 'Testing an AI response',
  presets: 'Generating preset answers', publishing: 'Publishing the knowledge base', ready: 'Setup complete',
};

async function call(path, method = 'GET', body) {
  const options = { method, cache: 'no-store' };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(body);
  }
  const result = await fetch(root + path, options);
  const data = await result.json();
  if (!result.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The request failed. Please retry.');
  return data;
}

export default function KnowledgeSettings() {
  const [sources, setSources] = useState(null);
  const [setup, setSetup] = useState(null);
  const [file, setFile] = useState(null);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [url, setUrl] = useState('');
  const [replacement, setReplacement] = useState(null);
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [pollError, setPollError] = useState('');
  const [presetPending, setPresetPending] = useState(false);

  async function refresh() {
    const data = await call('');
    setSources(data.sources || []);
    setSetup(data.setup || null);
    setPollError('');
  }

  useEffect(() => {
    refresh().catch(failure => setError(failure.message));
  }, []);

  const running = setup?.status === 'running';
  useEffect(() => {
    if (!running) return;
    let current = true;
    let timer;
    async function poll() {
      try {
        const state = await call('/setup');
        if (current) {
          setSetup(state);
          setPollError('');
          if (state.status === 'running') timer = setTimeout(poll, 750);
        }
      } catch (failure) {
        if (current) {
          setPollError(failure.message);
          timer = setTimeout(poll, 1500);
        }
      }
    }
    timer = setTimeout(poll, 750);
    return () => { current = false; clearTimeout(timer); };
  }, [running]);

  async function perform(action) {
    setError('');
    setBusy(true);
    try {
      await action();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  function resetEditor() {
    setReplacement(null);
    setFile(null);
    setFileInputKey(previous => previous + 1);
    setUrl('');
  }

  function replace(source) {
    resetEditor();
    setReplacement(source);
    if (source.kind === 'url') setUrl(source.name);
  }

  async function submitFile(event) {
    event.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    await perform(async () => {
      await call(replacement ? '/files/' + replacement.id : '/files', replacement ? 'PUT' : 'POST', form);
      resetEditor();
      await refresh();
    });
  }

  async function submitUrl(event) {
    event.preventDefault();
    await perform(async () => {
      await call(replacement ? '/urls/' + replacement.id : '/urls', replacement ? 'PUT' : 'POST', { url });
      resetEditor();
      await refresh();
    });
  }

  function remove(source) {
    perform(async () => {
      await call('/sources/' + source.id, 'DELETE');
      if (replacement?.id === source.id) resetEditor();
      await refresh();
    });
  }

  function startSetup() {
    perform(async () => {
      setSetup(await call('/setup', 'POST'));
      setPollError('');
      setAnswer(null);
    });
  }

  function testAnswer(event) {
    event.preventDefault();
    setAnswer(null);
    perform(async () => setAnswer(await call('/test', 'POST', { question })));
  }

  if (!sources) return <p role="status">{error || 'Loading the Knowledge Base…'}</p>;
  return <section className="knowledge-settings">
    <h2>Knowledge Base</h2>
    <p>Add documents or public webpages your AI should learn from. Changes stay in the draft until setup succeeds.</p>
    {error && <p role="alert">{error}</p>}
    {replacement && <div className="knowledge-replacement">
      <strong>Replacing {replacement.name}</strong>
      <button className="ownchat-secondary" onClick={resetEditor} disabled={busy}>Cancel replacement</button>
    </div>}
    <div className="knowledge-source-options">
      <form onSubmit={submitFile}>
        <h3>Document</h3>
        <p>PDF, Word (DOCX), Markdown, TXT or CSV. Maximum 10 MiB per file.</p>
        <label>Knowledge file
          <input key={fileInputKey} type="file" accept=".pdf,.docx,.md,.markdown,.txt,.csv"
            onChange={event => setFile(event.target.files[0] || null)} disabled={busy || running} />
        </label>
        <button type="submit" disabled={busy || running || !file}>{replacement ? 'Replace with file' : 'Add file'}</button>
      </form>
      <form onSubmit={submitUrl}>
        <h3>Public webpage</h3>
        <p>Enter a public HTML webpage URL. OwnChat reads its text when setup runs.</p>
        <label>Webpage URL
          <input type="url" required value={url} onChange={event => setUrl(event.target.value)}
            placeholder="https://example.com/about" disabled={busy || running} />
        </label>
        <button type="submit" disabled={busy || running || !url}>{replacement ? 'Replace with URL' : 'Add webpage'}</button>
      </form>
    </div>
    <h3>Draft sources ({sources.length})</h3>
    {sources.length ? <ul className="knowledge-source-list">
      {sources.map(source => <li key={source.id}>
        <div><strong>{source.name}</strong><small>{source.kind === 'url' ? 'Public webpage' : 'Document'}</small></div>
        <div className="knowledge-source-actions">
          <button className="ownchat-secondary" disabled={busy || running} aria-label={'Replace ' + source.name} onClick={() => replace(source)}>Replace</button>
          <button className="ownchat-secondary" disabled={busy || running} aria-label={'Delete ' + source.name} onClick={() => remove(source)}>Delete</button>
        </div>
      </li>)}
    </ul> : <p>No sources added yet.</p>}
    <PresetSettings activeVersion={setup?.active_version} running={running} onPending={setPresetPending} />
    <div className="knowledge-setup">
      <h2>Setup Wizard</h2>
      <p>Save both model configurations and add your sources. Setup will build and test a searchable Knowledge Base and generate the saved preset answers.</p>
      <p>{setup?.active_version != null ? 'Active version ' + setup.active_version + ' is available.' : 'No active Knowledge Base yet.'}</p>
      {setup && <>
        <label>Setup progress
          <progress max={100} value={setup.progress} />
        </label>
        <p role="status">{stages[setup.stage] || 'Preparing setup'} · {setup.progress}%</p>
        {pollError && <p role="alert">{pollError}</p>}
        {setup.error && <p role="alert">{setup.error}</p>}
        {setup.status === 'failed' && setup.active_version != null && <p>Your previous active version remains available.</p>}
      </>}
      <button onClick={startSetup} disabled={busy || running || presetPending || !sources.length}>
        {running ? 'Setup running…' : setup?.status === 'failed' ? 'Retry setup' :
          setup?.active_version != null ? 'Update Knowledge Base' : 'Start setup'}
      </button>
      {setup?.active_version != null && <form onSubmit={testAnswer}>
        <label>Test question
          <input value={question} required maxLength={4000} disabled={busy} onChange={event => {
            setQuestion(event.target.value);
            setAnswer(null);
          }} />
        </label>
        <button type="submit" className="ownchat-secondary" disabled={busy || !question.trim()}>Test active Knowledge Base</button>
        {answer && <div className="knowledge-answer">
          <strong>Answer · version {answer.active_version}</strong>
          <p>{answer.answer}</p>
          {!!answer.sources?.length && <small>Sources: {answer.sources.join(', ')}</small>}
        </div>}
      </form>}
    </div>
  </section>;
}
