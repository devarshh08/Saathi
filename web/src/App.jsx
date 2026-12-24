import { useCallback, useEffect, useRef, useState } from 'react';
import { getJSON, sendJSON } from './api.js';
import { Breathing, CrisisPanel, MoodScale, Orb, formatDay } from './components.jsx';
import Library from './Library.jsx';
import Markdown from './Markdown.jsx';
import Session from './Session.jsx';
import { DataSetup, ModelSetup } from './Setup.jsx';
import Sidebar from './Sidebar.jsx';

function Home({ status, caseFile, onStart, onResume, onDiscardOpen, starting }) {
  const [mood, setMood] = useState(null);
  const open = caseFile?.openSession;
  const name = status.companionName;
  const first = caseFile && caseFile.sessions.every((s) => !s.hasNotes);

  return (
    <div className="home">
      <Orb size="large" />
      <h1 className="home__title">{first ? `This is ${name}.` : 'Welcome back.'}</h1>
      <p className="home__lede">
        {first
          ? 'A private space to think out loud. Everything stays on this computer, in your case file.'
          : 'Take a moment to settle in. Your notes from last time are ready.'}
      </p>

      {open ? (
        <div className="home__open">
          <p>You have an unfinished session from {formatDay(open.date, true)}.</p>
          <div className="home__actions">
            <button type="button" className="button button--primary" onClick={() => onResume(open.id)}>
              Continue that session
            </button>
            <button type="button" className="button button--quiet" onClick={() => onDiscardOpen(open.id)} disabled={starting}>
              {starting ? 'Writing notes…' : 'End it and write notes'}
            </button>
          </div>
        </div>
      ) : (
        <form
          className="home__start"
          onSubmit={(e) => {
            e.preventDefault();
            onStart(mood);
          }}
        >
          <MoodScale legend="How are you feeling right now?" value={mood} onChange={setMood} />
          <button type="submit" className="button button--primary" disabled={starting}>
            Start a session
          </button>
        </form>
      )}
    </div>
  );
}

function Reader({ title, sessionId, markdown, onClose }) {
  const [transcript, setTranscript] = useState(null);
  const [showTranscript, setShowTranscript] = useState(false);
  const headingRef = useRef(null);

  useEffect(() => headingRef.current?.focus(), [title]);
  useEffect(() => {
    setShowTranscript(false);
    setTranscript(null);
  }, [sessionId]);

  async function toggleTranscript() {
    if (!transcript) {
      const s = await getJSON(`/api/sessions/${sessionId}`);
      setTranscript(s.entries);
    }
    setShowTranscript((v) => !v);
  }

  return (
    <article className="reader">
      <div className="reader__bar">
        <h1 ref={headingRef} tabIndex={-1}>
          {title}
        </h1>
        <button type="button" className="button button--quiet" onClick={onClose}>
          Close
        </button>
      </div>
      <Markdown text={markdown.replace(/^#\s.*\n+/, '')} className="reader__body" />
      {sessionId && (
        <>
          <button type="button" className="button button--quiet" onClick={toggleTranscript}>
            {showTranscript ? 'Hide transcript' : 'Show full transcript'}
          </button>
          {showTranscript && transcript && (
            <div className="reader__transcript">
              {transcript.map((e, i) => (
                <div key={i} className={`transcript__entry transcript__entry--${e.role}`}>
                  <span className="transcript__who">
                    {e.role === 'user' ? 'You' : e.role === 'safety' ? 'Safety note' : 'Companion'}, {e.time}
                  </span>
                  <Markdown text={e.text} />
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </article>
  );
}

export default function App() {
  const [status, setStatus] = useState(null);
  const [caseFile, setCaseFile] = useState(null);
  const [view, setView] = useState({ kind: 'home' });
  const [thinking, setThinking] = useState(false);
  const [breathing, setBreathing] = useState(false);
  const [help, setHelp] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState(null);

  const refresh = useCallback(() => getJSON('/api/casefile').then(setCaseFile).catch((e) => setError(e.message)), []);

  const checkStatus = useCallback(
    () =>
      getJSON('/api/status')
        .then((s) => {
          setStatus(s);
          document.title = s.companionName;
          return s;
        })
        .catch(() => setStatus({ offline: true })),
    [],
  );

  useEffect(() => {
    checkStatus().then((s) => s && !s.needsSetup && refresh());
  }, [checkStatus, refresh]);

  // The desktop app stops its server once the window has been closed for a while.
  const desktop = status?.desktop;
  useEffect(() => {
    if (!desktop) return;
    const beat = () => fetch('/api/heartbeat', { method: 'POST' }).catch(() => {});
    beat();
    const t = setInterval(beat, 15_000);
    return () => clearInterval(t);
  }, [desktop]);

  async function afterDataFolder() {
    setView({ kind: 'home' });
    setCaseFile(null);
    const s = await checkStatus();
    if (s && !s.needsSetup) await refresh();
  }

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape') return;
      setHelp(false);
      setSidebarOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  async function start(mood) {
    setStarting(true);
    setError(null);
    try {
      const { id } = await sendJSON('/api/sessions', { mood });
      setView({ kind: 'session', id, resume: false });
    } catch (e) {
      setError(e.message);
    } finally {
      setStarting(false);
    }
  }

  async function endOpen(id) {
    setStarting(true);
    setError(null);
    try {
      const result = await sendJSON(`/api/sessions/${id}/end`, {});
      await refresh();
      if (result.notes) setView({ kind: 'reader', title: 'Session notes', sessionId: id, markdown: result.notes });
    } catch (e) {
      setError(e.message);
    } finally {
      setStarting(false);
    }
  }

  async function onEnded(id, result) {
    await refresh();
    if (result.notes) setView({ kind: 'reader', title: 'Session notes', sessionId: id, markdown: result.notes });
    else setView({ kind: 'home' });
  }

  async function openSession(id) {
    setSidebarOpen(false);
    const s = await getJSON(`/api/sessions/${id}`);
    setView({ kind: 'reader', title: `Session on ${formatDay(s.date)}`, sessionId: id, markdown: s.notes ?? '' });
  }

  async function toggleHomework(line, done) {
    const { homework } = await sendJSON('/api/homework', { line, done }, 'PATCH');
    setCaseFile((c) => ({ ...c, homework }));
  }

  const inSession = view.kind === 'session';

  if (!status) return <div className="boot" />;

  if (status.needsSetup) {
    return (
      <div className="app app--setup">
        <main className="main">
          <DataSetup onDone={afterDataFolder} />
        </main>
      </div>
    );
  }

  const blocked = status.offline || !status.running || !status.modelInstalled || !status.embeddingInstalled;

  return (
    <div className="app">
      <header className="topbar">
        <button type="button" className="topbar__casefile button button--quiet" onClick={() => setSidebarOpen(true)}>
          Case file
        </button>
        <div className="topbar__presence">
          <Orb active={thinking} onClick={() => setBreathing(true)} label="Start a one-minute breathing exercise" />
          <span className="topbar__name">{status.companionName ?? 'Companion'}</span>
        </div>
        <button type="button" className="button button--help" onClick={() => setHelp(true)}>
          Need help now
        </button>
      </header>

      <Sidebar
        caseFile={caseFile}
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        locked={inSession}
        onOpenSession={openSession}
        onOpenProfile={() => {
          setSidebarOpen(false);
          setView({ kind: 'reader', title: 'Your profile', markdown: caseFile?.profile ?? '' });
        }}
        onOpenLibrary={() => {
          setSidebarOpen(false);
          setView({ kind: 'library' });
        }}
        onToggleHomework={toggleHomework}
        onChangeDataFolder={
          status.desktop
            ? () => {
                setSidebarOpen(false);
                setView({ kind: 'datafolder' });
              }
            : null
        }
      />

      <main className="main">
        {status.offline ? (
          <div className="home">
            <Orb size="large" />
            <h1 className="home__title">Saathi isn’t running</h1>
            <p className="home__lede">Close this window and open Saathi again.</p>
            <button type="button" className="button button--primary" onClick={checkStatus}>
              Check again
            </button>
          </div>
        ) : blocked ? (
          <ModelSetup status={status} onDone={checkStatus} />
        ) : view.kind === 'datafolder' ? (
          <DataSetup current={status.dataDir} onDone={afterDataFolder} onCancel={() => setView({ kind: 'home' })} />
        ) : view.kind === 'session' ? (
          <Session
            key={view.id}
            id={view.id}
            resume={view.resume}
            status={status}
            onThinking={setThinking}
            onEnded={(result) => onEnded(view.id, result)}
          />
        ) : view.kind === 'reader' ? (
          <Reader {...view} onClose={() => setView({ kind: 'home' })} />
        ) : view.kind === 'library' ? (
          <Library onClose={() => setView({ kind: 'home' })} />
        ) : (
          <Home
            status={status}
            caseFile={caseFile}
            starting={starting}
            onStart={start}
            onResume={(id) => setView({ kind: 'session', id, resume: true })}
            onDiscardOpen={endOpen}
          />
        )}
        {error && (
          <p className="notice notice--error" role="alert">
            {error}
          </p>
        )}
      </main>

      {help && (
        <div className="overlay" role="dialog" aria-modal="true" aria-label="Helplines" onClick={() => setHelp(false)}>
          <div onClick={(e) => e.stopPropagation()}>
            <CrisisPanel resources={status.crisisResources ?? []} onClose={() => setHelp(false)} />
          </div>
        </div>
      )}
      {breathing && <Breathing onClose={() => setBreathing(false)} />}
    </div>
  );
}
