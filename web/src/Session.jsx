import { useEffect, useRef, useState } from 'react';
import { getJSON, sendJSON, stream } from './api.js';
import { CrisisPanel, MoodScale } from './components.jsx';
import Markdown from './Markdown.jsx';

function SourcesLine({ items }) {
  const names = items.map((s) => (s.kind === 'card' ? s.title : `${s.title}, p. ${s.page}`));
  const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0];
  return <p className="turn__sources">Related: {list}</p>;
}

/** One live conversation. */
export default function Session({ id, resume, status, onThinking, onEnded }) {
  const [entries, setEntries] = useState([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [flagged, setFlagged] = useState(null); // { level, resources } from the safety screen
  const [showCrisis, setShowCrisis] = useState(false);
  const [ending, setEnding] = useState(false);
  const [moodEnd, setMoodEnd] = useState(null);
  const [writingNotes, setWritingNotes] = useState(false);
  const started = useRef(false);
  const bottomRef = useRef(null);
  const inputRef = useRef(null);
  const name = status.companionName;

  useEffect(() => onThinking(busy || writingNotes), [busy, writingNotes, onThinking]);

  // Keep the newest words in view while they stream in.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end', behavior: 'smooth' });
  }, [entries, showCrisis, ending]);

  async function runStream(url, body) {
    setBusy(true);
    setError(null);
    setEntries((e) => [...e, { role: 'assistant', text: '', streaming: true }]);
    const patchLast = (fn) =>
      setEntries((e) => {
        const copy = e.slice();
        copy[copy.length - 1] = fn(copy[copy.length - 1]);
        return copy;
      });
    try {
      await stream(url, body, (ev) => {
        if (ev.type === 'token') patchLast((m) => ({ ...m, text: m.text + ev.text }));
        else if (ev.type === 'done') patchLast((m) => ({ ...m, text: ev.text || m.text, streaming: false }));
        else if (ev.type === 'replace') patchLast((m) => ({ ...m, text: ev.text }));
        else if (ev.type === 'sources') patchLast((m) => ({ ...m, sources: ev.items }));
        else if (ev.type === 'safety') {
          setFlagged((f) => (f?.level === 'high' ? f : { level: ev.level, resources: ev.resources }));
          setShowCrisis(true);
        } else if (ev.type === 'error') setError(ev.message);
      });
    } catch (err) {
      setError(err.message);
    } finally {
      setEntries((e) => {
        const last = e[e.length - 1];
        if (last?.role === 'assistant' && !last.text.trim()) return e.slice(0, -1);
        return e.map((m) => (m.streaming ? { ...m, streaming: false } : m));
      });
      setBusy(false);
      inputRef.current?.focus();
    }
  }

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (resume) {
      getJSON(`/api/sessions/${id}`)
        .then((s) => setEntries(s.entries.filter((e) => e.role !== 'safety')))
        .catch((err) => setError(err.message));
    } else {
      runStream(`/api/sessions/${id}/opening`);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  async function send(e) {
    e?.preventDefault();
    const text = draft.trim();
    if (!text || busy) return;
    setDraft('');
    setEntries((list) => [...list, { role: 'user', text }]);
    await runStream(`/api/sessions/${id}/messages`, { text });
  }

  function onKeyDown(e) {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) send(e);
  }

  async function finish() {
    setWritingNotes(true);
    setError(null);
    try {
      const result = await sendJSON(`/api/sessions/${id}/end`, { mood: moodEnd });
      onEnded(result);
    } catch (err) {
      setError(err.message);
      setWritingNotes(false);
    }
  }

  const hasUserTurn = entries.some((m) => m.role === 'user');

  return (
    <div className="session">
      <div className="conversation" aria-live="polite" aria-busy={busy}>
        {entries.map((m, i) =>
          m.role === 'user' ? (
            <div key={i} className="turn turn--you">
              <span className="visually-hidden">You said:</span>
              <Markdown text={m.text} />
            </div>
          ) : (
            <div key={i} className={`turn turn--companion${m.streaming ? ' is-streaming' : ''}`}>
              <span className="visually-hidden">{name} said:</span>
              {m.text ? <Markdown text={m.text} /> : <p className="turn__waiting">{name} is listening…</p>}
              {m.sources?.length > 0 && !m.streaming && <SourcesLine items={m.sources} />}
            </div>
          ),
        )}
        {showCrisis && (
          <CrisisPanel
            resources={flagged?.resources ?? status.crisisResources}
            flagged={Boolean(flagged)}
            level={flagged?.level}
            onClose={() => setShowCrisis(false)}
          />
        )}
        {error && (
          <p className="notice notice--error" role="alert">
            {error}
          </p>
        )}
        <div ref={bottomRef} />
      </div>

      {writingNotes ? (
        <div className="ending">
          <p className="ending__working">Writing your session notes. This can take a minute.</p>
        </div>
      ) : ending ? (
        <div className="ending">
          <MoodScale legend="How do you feel now?" value={moodEnd} onChange={setMoodEnd} />
          <div className="ending__actions">
            <button type="button" className="button button--primary" onClick={finish}>
              End session and write notes
            </button>
            <button type="button" className="button button--quiet" onClick={() => setEnding(false)}>
              Keep talking
            </button>
          </div>
        </div>
      ) : (
        <form className="composer" onSubmit={send}>
          <label htmlFor="composer-input" className="visually-hidden">
            Your message
          </label>
          <textarea
            id="composer-input"
            ref={inputRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Write whatever is on your mind"
            rows={Math.min(8, Math.max(2, draft.split('\n').length))}
            autoFocus
          />
          <div className="composer__row">
            <span className="composer__hint">Enter to send, Shift+Enter for a new line</span>
            <div className="composer__actions">
              {hasUserTurn && (
                <button type="button" className="button button--quiet" onClick={() => setEnding(true)} disabled={busy}>
                  End session
                </button>
              )}
              <button type="submit" className="button button--primary" disabled={busy || !draft.trim()}>
                Send
              </button>
            </div>
          </div>
        </form>
      )}
    </div>
  );
}
