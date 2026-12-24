import { useEffect, useState } from 'react';

const emptyModel = { provider: '', model: '', base_url: '', api_key: '', parameters: {} };
const kinds = ['chat', 'embedding'];
const names = { chat: 'Chat', embedding: 'Embedding' };
const parameterLabels = { temperature: 'Temperature', max_tokens: 'Maximum output tokens', timeout: 'Timeout (seconds)', dimensions: 'Embedding dimensions' };

function draft(config) {
  return { ...emptyModel, ...config, api_key: '', clear_key: false };
}

function ModelForm({ kind, providers, value, saved, onChange, onSave, request, busy, setBusy }) {
  const [message, setMessage] = useState('');
  const [error, setError] = useState(false);
  const title = names[kind];
  const provider = providers.find(item => item.id === value.provider);
  const hasStoredKey = Boolean(saved?.api_key_set && saved.provider === value.provider &&
    (saved.base_url || '') === (value.base_url || ''));
  const savedKey = hasStoredKey && !value.clear_key;

  function update(fields) {
    onChange({ ...value, ...fields });
    setMessage('');
  }

  function selectProvider(id) {
    const selected = providers.find(item => item.id === id);
    update({ ...emptyModel, provider: id, base_url: selected?.default_url || '', clear_key: false });
  }

  function modelPayload() {
    const payload = {
      kind, provider: value.provider, model: value.model, base_url: value.base_url || null,
      parameters: Object.fromEntries(Object.entries(value.parameters).filter(([, input]) => input !== '')
        .map(([key, input]) => [key, Number(input)])),
    };
    if (value.api_key || value.clear_key) payload.api_key = value.api_key;
    return payload;
  }

  async function submit(test) {
    setBusy(true);
    setMessage(test ? 'Testing connection…' : 'Saving model settings…');
    setError(false);
    try {
      const result = await request(test ? '/api/admin/models/test' : '/api/admin/models', modelPayload());
      if (!test) onSave(result);
      setMessage(`${title} model ${test ? 'connection successful' : 'saved'}.`);
    } catch (failure) {
      setMessage(failure.message);
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  // A user can keep an existing credential only for its saved provider and endpoint.
  return <form className="model-form" onSubmit={event => { event.preventDefault(); submit(false); }}>
    <h3>{title} model</h3>
    <p>{kind === 'chat' ? 'Generates answers to visitor questions.' : 'Transforms documents and search queries into numerical vectors.'}</p>
    <label>{title} model provider
      <select required value={value.provider} onChange={event => selectProvider(event.target.value)} disabled={busy}>
        <option value="">Select a provider</option>
        {providers.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
      </select>
    </label>
    <label>{title} model ID
      <input required value={value.model} disabled={busy} onChange={event => update({ model: event.target.value })} />
    </label>
    <label>{title} model base URL
      <input type="url" required={Boolean(provider?.url_required)} value={value.base_url || ''} disabled={busy}
        placeholder="Provider default" onChange={event => update({ base_url: event.target.value, api_key: '', clear_key: false })} />
    </label>
    <label>{title} model API key
      <input type="password" autoComplete="off" required={Boolean(provider?.key_required && !savedKey)}
        disabled={busy} value={value.api_key} placeholder={savedKey ? 'Saved — leave blank to keep' : 'Enter API key'}
        onChange={event => update({ api_key: event.target.value, clear_key: false })} />
    </label>
    {hasStoredKey && !provider?.key_required && <label className="model-clear-key">
      <input type="checkbox" disabled={busy} checked={value.clear_key} onChange={event => update({ clear_key: event.target.checked, api_key: '' })} />
      Remove saved API key
    </label>}
    {!!provider?.parameters?.length && <details>
      <summary>Advanced {kind} settings</summary>
      <p>Leave blank to use the provider defaults.</p>
      {provider.parameters.map(parameter => <label key={parameter}>{title} {parameterLabels[parameter] || parameter}
        <input type="number" min={parameter === 'temperature' ? 0 : 1} step={parameter === 'temperature' || parameter === 'timeout' ? 'any' : 1}
          disabled={busy} value={value.parameters[parameter] ?? ''}
          onChange={event => update({ parameters: { ...value.parameters, [parameter]: event.target.value } })} />
      </label>)}
    </details>}
    {message && <p role={error ? 'alert' : 'status'}>{message}</p>}
    <div className="model-actions">
      <button type="button" disabled={busy} onClick={event => { if (event.currentTarget.form.reportValidity()) submit(true); }}>Test {kind} model</button>
      <button type="submit" disabled={busy}>Save {kind} model</button>
    </div>
  </form>;
}

export default function ModelSettings({ request }) {
  const [settings, setSettings] = useState(null);
  const [drafts, setDrafts] = useState({ chat: draft(null), embedding: draft(null) });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState({ chat: false, embedding: false });
  const [templateVersions, setTemplateVersions] = useState({ chat: 0, embedding: 0 });
  useEffect(() => {
    let active = true;
    request('/api/admin/models').then(data => {
      if (!active) return;
      if (!data.providers) throw new Error('Model configuration is unavailable.');
      setSettings(data);
      setDrafts({ chat: draft(data.chat), embedding: draft(data.embedding) });
    }).catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [request]);

  function applyTemplate(template) {
    setDrafts(previous => ({
      ...previous,
      ...Object.fromEntries(kinds.filter(kind => template[kind]).map(kind => {
        const config = template[kind];
        const provider = settings.providers[kind].find(item => item.id === config.provider);
        return [kind, draft({ ...config, base_url: config.base_url || provider?.default_url || '' })];
      })),
    }));
    setTemplateVersions(previous => ({
      ...previous,
      ...Object.fromEntries(kinds.filter(kind => template[kind]).map(kind => [kind, previous[kind] + 1])),
    }));
  }

  function save(kind, updated) {
    setSettings(previous => ({ ...previous, [kind]: updated[kind] }));
    setDrafts(previous => ({ ...previous, [kind]: draft(updated[kind]) }));
  }

  return <section className="model-settings">
    <h2>AI model configuration</h2>
    <p>Choose and test separate chat and embedding models. API keys are saved on the server and hidden after saving.</p>
    {!settings ? <p role="status">{error || 'Loading AI model options…'}</p> : <>
      <h3>Recommended configurations</h3>
      <div className="model-templates">
        {settings.templates.map(template => <button className="model-template" type="button" key={template.id}
          disabled={busy.chat || busy.embedding} onClick={() => applyTemplate(template)}>
          <strong>{template.label}</strong><small>{template.description}</small>
        </button>)}
      </div>
      <div className="model-configurations">{kinds.map(kind => <ModelForm key={`${kind}-${templateVersions[kind]}`} kind={kind} providers={settings.providers[kind]}
        request={request} value={drafts[kind]} saved={settings[kind]} busy={busy[kind]}
        setBusy={value => setBusy(previous => ({ ...previous, [kind]: value }))}
        onChange={value => setDrafts(previous => ({ ...previous, [kind]: value }))}
        onSave={updated => save(kind, updated)} />)}</div>
    </>}
  </section>;
}
