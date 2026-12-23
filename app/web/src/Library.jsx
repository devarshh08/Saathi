import { useEffect, useRef, useState } from 'react';
import { getJSON } from './api.js';
import Markdown from './Markdown.jsx';

/** The exercises the companion draws on, readable on their own. */
export default function Library({ onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [openId, setOpenId] = useState(null);
  const headingRef = useRef(null);

  useEffect(() => {
    getJSON('/api/library').then(setData).catch((e) => setError(e.message));
  }, []);
  useEffect(() => headingRef.current?.focus(), [openId]);

  const card = data?.cards.find((c) => c.id === openId);

  if (card) {
    return (
      <article className="reader">
        <div className="reader__bar">
          <h1 ref={headingRef} tabIndex={-1}>
            {card.title}
          </h1>
          <button type="button" className="button button--quiet" onClick={() => setOpenId(null)}>
            All exercises
          </button>
        </div>
        <p className="library__meta">{card.approach}</p>
        <Markdown text={card.text} className="reader__body" />
        <p className="library__based">Based on {card.basedOn}.</p>
      </article>
    );
  }

  return (
    <article className="reader">
      <div className="reader__bar">
        <h1 ref={headingRef} tabIndex={-1}>
          Exercises
        </h1>
        <button type="button" className="button button--quiet" onClick={onClose}>
          Close
        </button>
      </div>
      {error && <p className="notice notice--error">{error}</p>}
      {data && data.cards.length === 0 && (
        <p className="library__empty">
          The library is empty. Build it by running <code>npm run kb</code> in the app folder.
        </p>
      )}
      {data && data.cards.length > 0 && (
        <>
          <p className="library__intro">
            Techniques your companion can suggest in a session. You can also try them on your own.
          </p>
          <ul className="library__list">
            {data.cards.map((c) => (
              <li key={c.id}>
                <button type="button" onClick={() => setOpenId(c.id)}>
                  <span className="library__title">{c.title}</span>
                  <span className="library__when">{c.useWhen}</span>
                </button>
              </li>
            ))}
          </ul>
          {data.sources.length > 0 && (
            <section className="library__sources">
              <h2>Reference manuals</h2>
              <ul>
                {data.sources.map((s) => (
                  <li key={s.id}>
                    {s.title}. <span className="library__license">{s.license}.</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </article>
  );
}
