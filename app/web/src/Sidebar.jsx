import { formatDay } from './components.jsx';

function moodText(s) {
  if (s.moodStart && s.moodEnd) return `Mood ${s.moodStart} to ${s.moodEnd}`;
  if (s.moodStart) return `Mood ${s.moodStart}`;
  return null;
}

/** The case file: past sessions, homework and the profile. */
export default function Sidebar({
  caseFile,
  onOpenSession,
  onOpenProfile,
  onOpenLibrary,
  onToggleHomework,
  onChangeDataFolder,
  open,
  onClose,
  locked,
}) {
  const sessions = caseFile?.sessions.filter((s) => s.hasNotes) ?? [];
  const homework = caseFile?.homework ?? [];
  const todo = homework.filter((h) => !h.done);
  const done = homework.filter((h) => h.done).slice(-3);

  return (
    <aside className={`casefile${open ? ' is-open' : ''}`} aria-label="Case file">
      <div className="casefile__head">
        <h2>Case file</h2>
        <button type="button" className="casefile__close button button--quiet" onClick={onClose}>
          Close
        </button>
      </div>

      <section className="casefile__section">
        <h3>Between sessions</h3>
        {homework.length === 0 ? (
          <p className="casefile__empty">Things you agree to try will show up here.</p>
        ) : (
          <ul className="homework">
            {[...todo, ...done].map((h) => (
              <li key={h.line}>
                <label>
                  <input type="checkbox" checked={h.done} onChange={(e) => onToggleHomework(h.line, e.target.checked)} />
                  <span>{h.text}</span>
                </label>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="casefile__section casefile__sessions">
        <h3>Sessions</h3>
        {locked && sessions.length > 0 && (
          <p className="casefile__empty">You can read past notes after this session ends.</p>
        )}
        {sessions.length === 0 ? (
          <p className="casefile__empty">After your first session, its notes will be kept here.</p>
        ) : (
          <ol className="sessions">
            {sessions.map((s) => (
              <li key={s.id}>
                <button type="button" onClick={() => onOpenSession(s.id)} disabled={locked}>
                  <span className="sessions__date">{formatDay(s.date)}</span>
                  {moodText(s) && <span className="sessions__mood">{moodText(s)}</span>}
                  {s.brief && <span className="sessions__brief">{s.brief}</span>}
                </button>
              </li>
            ))}
          </ol>
        )}
      </section>

      <div className="casefile__foot">
        <button type="button" className="button button--quiet" onClick={onOpenProfile} disabled={locked}>
          Your profile
        </button>
        <button type="button" className="button button--quiet" onClick={onOpenLibrary} disabled={locked}>
          Exercises
        </button>
        {onChangeDataFolder && (
          <button type="button" className="button button--quiet" onClick={onChangeDataFolder} disabled={locked}>
            Data folder
          </button>
        )}
      </div>
    </aside>
  );
}
