import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

const defaults = {
  name: 'OwnChat', avatar: '', description: '', welcome: '', system_prompt: '',
  language: 'Match the visitor', tone: 'Friendly and helpful', show_sources: true,
  answer_mode: 'knowledge-only', access_mode: 'login', daily_user_limit: 10, daily_global_limit: 100,
};

const accessChoices = [
  ['public', 'Public chat', 'Anyone can use preset answers and ask live questions within the daily limits.'],
  ['limited', 'Limited public chat', 'Visitors can use the published preset answers. Signing in unlocks free-text questions.'],
  ['login', 'Login required', 'Only signed-in visitors can use the AI.'],
];
const answerChoices = [
  ['knowledge-only', 'Knowledge Base only', 'The AI answers using the published sources and acknowledges missing information.'],
  ['mixed', 'Mixed answers', 'The AI may supplement the Knowledge Base with general knowledge.'],
];

export default function ChatSettings({ request }) {
  const [settings, setSettings] = useState(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [readingAvatar, setReadingAvatar] = useState(false);
  useEffect(() => {
    let active = true;
    request('/api/admin/chat-settings').then(data => {
      if (active) setSettings(Object.fromEntries(Object.entries(defaults).map(([k, fallback]) => [k, data[k] ?? fallback])));
    }).catch(failure => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [request]);
  function update(key, value) {
    setSettings(previous => ({ ...previous, [key]: value }));
    setMessage('');
    setError('');
  }
  async function save(event) {
    event.preventDefault();
    setBusy(true);
    setMessage('');
    setError('');
    try {
      setSettings(await request('/api/admin/chat-settings', settings));
      setMessage('AI settings saved.');
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }
  function avatarChange(event) {
    const file = event.target.files[0];
    if (!file) return;
    if (file.size > 256 * 1024 || !['image/png', 'image/jpeg', 'image/gif', 'image/webp'].includes(file.type)) {
      setError('Choose a PNG, JPEG, GIF or WebP image up to 256 KiB.');
      return;
    }
    setReadingAvatar(true);
    const reader = new FileReader();
    reader.onload = () => update('avatar', reader.result);
    reader.onerror = () => setError('Could not read this image.');
    reader.onloadend = () => setReadingAvatar(false);
    reader.readAsDataURL(file);
  }
  const textInput = (key, label, maxLength) => (
    <label key={key}>{label}<input value={settings[key]} maxLength={maxLength} required={key === 'name'}
      onChange={event => update(key, event.target.value)} /></label>
  );
  const textArea = (key, label, maxLength) => (
    <label>{label}<textarea value={settings[key]} maxLength={maxLength} onChange={event => update(key, event.target.value)} /></label>
  );
  const choices = (key, title, values) => (
    <fieldset className="registration-options"><legend>{title}</legend>
      {values.map(([value, name, description]) => <label className="registration-option" key={value}>
        <input type="radio" name={key} checked={settings[key] === value}
          onChange={() => update(key, value)} />
        <span><strong>{name}</strong><small>{description}</small></span>
      </label>)}
    </fieldset>
  );
  if (!settings) return <section className="knowledge-settings"><h2>Personalize your AI</h2>
    {error ? <p role="alert">{error}</p> : <p role="status">Loading AI settings…</p>}
  </section>;
  return <section className="knowledge-settings">
    <h2>Personalize your AI</h2>
    <p>Choose how your AI appears, answers questions and controls visitor access.</p>
    <form onSubmit={save}>
      <fieldset disabled={busy || readingAvatar} className="chat-settings-fields">
        {textInput('name', 'AI name', 80)}
        <label>Avatar (PNG, JPEG, GIF or WebP, up to 256 KiB)
          <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" onChange={avatarChange} />
        </label>
        {settings.avatar && <div className="avatar-controls">
          <img className="chat-avatar" src={settings.avatar} alt="AI avatar preview" />
          <button className="ownchat-secondary" type="button" onClick={() => update('avatar', '')}>Remove avatar</button>
        </div>}
        {textArea('description', 'Introduction', 1000)}
        {textArea('welcome', 'Welcome message', 1000)}
        {textArea('system_prompt', 'AI instructions (system prompt)', 4000)}
        {textInput('language', 'Answer language', 100)}
        {textInput('tone', 'Answer tone', 100)}
        <label className="chat-checkbox"><input type="checkbox" checked={settings.show_sources}
          onChange={event => update('show_sources', event.target.checked)} /> Show source names with answers</label>
        {choices('answer_mode', 'How should the AI answer?', answerChoices)}
        {choices('access_mode', 'Who can ask questions?', accessChoices)}
        <p>Daily limits reset at midnight UTC. These limit live questions in OwnChat, independently of your AI provider's free allowance. Zero blocks live questions.</p>
        <label>Daily questions per visitor
          <input type="number" min={0} max={1000000} value={settings.daily_user_limit} required
            onChange={event => update('daily_user_limit', Number(event.target.value))} />
        </label>
        <label>Daily questions across all visitors
          <input type="number" min={0} max={1000000} value={settings.daily_global_limit} required
            onChange={event => update('daily_global_limit', Number(event.target.value))} />
        </label>
        <button type="submit" disabled={busy || readingAvatar}>{busy ? 'Saving…' : 'Save AI settings'}</button>
      </fieldset>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
    </form>
    <Link to="/chat">Open your chat page</Link>
  </section>;
}
