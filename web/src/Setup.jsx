import { useState } from 'react';
import { sendJSON, stream } from './api.js';
import { Orb, formatDay } from './components.jsx';

function FolderSummary({ info }) {
  if (!info) return null;
  if (!info.exists) return <p className="setup__note">This folder doesn't exist yet. Saathi will create it.</p>;
  if (info.isSaathi) {
    return (
      <p className="setup__note">
        Saathi data with {info.sessions} {info.sessions === 1 ? 'session' : 'sessions'}
        {info.lastOpenedBy ? `, last opened on ${info.lastOpenedBy.device} (${formatDay(info.lastOpenedBy.at, true)})` : ''}.
      </p>
    );
  }
  if (!info.empty) return <p className="setup__note">This folder has other files in it, so Saathi will make a “Saathi data” folder inside it.</p>;
  return <p className="setup__note">Empty folder. Saathi will keep your data here.</p>;
}

/** Choose where the case file lives: a new folder, or one copied from another device. */
export function DataSetup({ current, onDone, onCancel }) {
  const [mode, setMode] = useState(null); // 'new' | 'existing'
  const [dir, setDir] = useState('');
  const [info, setInfo] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [inUse, setInUse] = useState(false);

  async function pick(which) {
    setMode(which);
    setError(null);
    setInUse(false);
    setBusy(true);
    try {
      const r = await sendJSON('/api/setup/pick', { purpose: which });
      if (r.dir) {
        setDir(r.dir);
        setInfo(r.info);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function inspectTyped() {
    if (!dir.trim()) return;
    try {
      setInfo((await sendJSON('/api/setup/inspect', { dir })).info);
    } catch (e) {
      setError(e.message);
    }
  }

  async function use(force = false) {
    setBusy(true);
    setError(null);
    try {
      const r = await fetch('/api/setup/use', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ dir, mode, force }),
      });
      const data = await r.json();
      if (!r.ok) {
        setInUse(Boolean(data.inUseElsewhere));
        throw new Error(data.error);
      }
      onDone(data.dataDir);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="setup">
      <Orb size="large" />
      <h1 className="home__title">{current ? 'Your data folder' : 'Where should Saathi keep your data?'}</h1>
      <p className="home__lede">
        Your profile, session notes and transcripts are saved as plain files in one folder on this computer. To continue
        on another computer, copy the whole folder there and open it in Saathi.
      </p>
      {current && <p className="setup__current">Now using: {current}</p>}

      <div className="setup__choices">
        <button type="button" className={`setup__choice${mode === 'new' ? ' is-selected' : ''}`} onClick={() => pick('new')} disabled={busy}>
          <span className="setup__choice-title">Start fresh</span>
          <span className="setup__choice-text">Choose an empty folder, or anywhere you like, such as Documents.</span>
        </button>
        <button type="button" className={`setup__choice${mode === 'existing' ? ' is-selected' : ''}`} onClick={() => pick('existing')} disabled={busy}>
          <span className="setup__choice-title">Continue from another device</span>
          <span className="setup__choice-text">Open a Saathi data folder you copied from another computer.</span>
        </button>
      </div>

      {mode && (
        <div className="setup__chosen">
          <label htmlFor="setup-dir">Folder</label>
          <input
            id="setup-dir"
            type="text"
            value={dir}
            placeholder="The folder picker opens in a separate window, or type a path here"
            onChange={(e) => {
              setDir(e.target.value);
              setInfo(null);
            }}
            onBlur={inspectTyped}
          />
          <FolderSummary info={info} />
          {error && (
            <p className="notice notice--error" role="alert">
              {error}
            </p>
          )}
          <div className="home__actions">
            {inUse ? (
              <button type="button" className="button button--primary" onClick={() => use(true)} disabled={busy}>
                It's closed there, open anyway
              </button>
            ) : (
              <button type="button" className="button button--primary" onClick={() => use(false)} disabled={busy || !dir.trim()}>
                {mode === 'existing' ? 'Open this folder' : 'Use this folder'}
              </button>
            )}
            {onCancel && (
              <button type="button" className="button button--quiet" onClick={onCancel}>
                Cancel
              </button>
            )}
          </div>
        </div>
      )}
      {!mode && onCancel && (
        <button type="button" className="button button--quiet" onClick={onCancel}>
          Keep using this folder
        </button>
      )}
    </div>
  );
}

const GB = (n) => (n / 1e9).toFixed(1);

/** One-time model download; after this Saathi works with Wi-Fi off. */
export function ModelSetup({ status, onDone }) {
  const [progress, setProgress] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function download() {
    setBusy(true);
    setError(null);
    try {
      await stream('/api/models/download', {}, (ev) => {
        if (ev.type === 'progress') setProgress(ev);
        else if (ev.type === 'error') setError(ev.message);
        else if (ev.type === 'done') onDone();
      });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  if (!status.running) {
    return (
      <div className="setup">
        <Orb size="large" />
        <h1 className="home__title">The model isn’t running</h1>
        <p className="home__lede">Close Saathi and open it again. If this keeps happening, restart your computer.</p>
      </div>
    );
  }

  if (status.customModel && !status.modelInstalled) {
    return (
      <div className="setup">
        <Orb size="large" />
        <h1 className="home__title">Saathi’s model is missing</h1>
        <p className="home__lede">
          This copy of Saathi should include its language model in the <code>models</code> folder next to Saathi.cmd,
          but it isn’t there. Get a fresh copy of the package and unzip all of it.
        </p>
      </div>
    );
  }

  const what = status.modelInstalled
    ? 'its search model (about 0.6 GB)'
    : status.embeddingInstalled
      ? 'its language model (about 3.5 GB)'
      : 'its language and search models (about 4 GB)';
  const pct = progress?.total ? Math.round((100 * progress.completed) / progress.total) : null;
  return (
    <div className="setup">
      <Orb size="large" />
      <h1 className="home__title">One download, then it’s all offline</h1>
      <p className="home__lede">
        Saathi needs {what}. This is the only time it uses the internet. After this it runs entirely on this computer,
        with Wi-Fi off.
      </p>
      {busy || progress ? (
        <div className="setup__progress" aria-live="polite">
          <progress max="100" value={pct ?? undefined} />
          <p className="setup__note">
            {progress?.total ? `${GB(progress.completed)} of ${GB(progress.total)} GB` : progress?.status ?? 'Starting…'}
          </p>
        </div>
      ) : (
        <button type="button" className="button button--primary" onClick={download}>
          Download now
        </button>
      )}
      {error && (
        <>
          <p className="notice notice--error" role="alert">
            {error}
          </p>
          <button type="button" className="button button--quiet" onClick={download} disabled={busy}>
            Try again
          </button>
        </>
      )}
    </div>
  );
}
