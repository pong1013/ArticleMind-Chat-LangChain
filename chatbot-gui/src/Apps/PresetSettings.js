import { useEffect, useState } from 'react';

const endpoint = '/api/admin/presets';

async function call(path = '', payload) {
  const options = payload === undefined ? { cache: 'no-store' } : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  };
  const result = await fetch(endpoint + path, options);
  const data = await result.json();
  if (!result.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Preset request failed.');
  return data;
}

export default function PresetSettings({ activeVersion, running, onPending }) {
  const [draft, setDraft] = useState(null);
  const [published, setPublished] = useState([]);
  const [version, setVersion] = useState(null);
  const [editedAnswers, setEditedAnswers] = useState({});
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    call().then(data => {
      if (!active) return;
      setDraft(previous => previous ?? data.draft ?? []);
      setPublished(data.published || []);
      setVersion(data.active_version);
      setEditedAnswers({});
    }).catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [activeVersion]);

  useEffect(() => {
    onPending(dirty || busy);
  }, [dirty, busy, onPending]);

  function changeDraft(updated) {
    setDraft(updated);
    setDirty(true);
    setMessage('');
    setError('');
  }

  async function perform(action) {
    setBusy(true);
    setMessage('');
    setError('');
    try {
      await action();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  function saveDraft(event) {
    event.preventDefault();
    perform(async () => {
      const data = await call('', { questions: draft });
      setDraft(data.draft);
      setPublished(data.published);
      setVersion(data.active_version);
      setDirty(false);
      setMessage('Preset questions saved. Run setup to publish the draft.');
    });
  }

  function saveAnswer(item) {
    perform(async () => {
      const data = await call('/' + item.id + '/answer', {
        active_version: version, answer: editedAnswers[item.id] ?? item.answer,
      });
      setPublished(data.published);
      setVersion(data.active_version);
      setEditedAnswers(previous => {
        const updated = { ...previous };
        delete updated[item.id];
        return updated;
      });
      setMessage('Published answer updated.');
    });
  }

  return <section className="preset-settings">
    <h3>Preset questions and answers</h3>
    <p>Setup generates answers to the saved draft questions using the current knowledge and AI settings.
      Visitors can open a published answer once per version without a live model request.</p>
    {error && <p role="alert">{error}</p>}
    {!draft ? <p role="status">Loading preset questions…</p> : <>
      <form onSubmit={saveDraft}>
        <fieldset disabled={running || busy}>
          <legend>Draft questions</legend>
          {draft.map((item, index) => <div className="preset-editor" key={item.id ?? 'new-' + index}>
            <label>Preset question {index + 1}
              <input value={item.question} required maxLength={4000}
                onChange={event => changeDraft(draft.map((row, i) =>
                  i === index ? { ...row, question: event.target.value } : row))} />
            </label>
            <button type="button" className="ownchat-secondary" aria-label={'Remove preset question ' + (index + 1)}
              onClick={() => changeDraft(draft.filter((_, i) => i !== index))}>Remove</button>
          </div>)}
          <div className="preset-buttons">
            <button type="button" className="ownchat-secondary" disabled={draft.length >= 20}
              onClick={() => changeDraft([...draft, { question: '' }])}>Add question</button>
            <button type="submit" disabled={!dirty}>Save preset questions</button>
          </div>
        </fieldset>
      </form>
      <h4>Published answers</h4>
      {published.length ? <>
        <p>Active version {version}. Editing an answer publishes the edit immediately. The next successful setup regenerates answers.</p>
        {published.map(item => <form key={item.id} onSubmit={event => { event.preventDefault(); saveAnswer(item); }}>
          <label>Answer for {item.question}
            <textarea value={editedAnswers[item.id] ?? item.answer} required maxLength={16000}
              disabled={running || busy}
              onChange={event => setEditedAnswers(previous => ({ ...previous, [item.id]: event.target.value }))} />
          </label>
          {!!item.sources?.length && <small>Sources: {item.sources.join(', ')}</small>}
          <button type="submit" disabled={running || busy || !(editedAnswers[item.id] ?? '').trim()}
            className="ownchat-secondary">Save answer for {item.question}</button>
        </form>)}
      </> : <p>Setup will generate and publish the saved questions and their answers here.</p>}
    </>}
    {message && <p role="status">{message}</p>}
  </section>;
}
