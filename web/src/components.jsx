import { useEffect, useId, useRef, useState } from 'react';

/** The breathing orb. Slowly breathes while the companion is replying. */
export function Orb({ active = false, size = 'small', onClick, label }) {
  const cls = `orb orb--${size}${active ? ' is-active' : ''}`;
  if (!onClick) return <span className={cls} aria-hidden="true" />;
  return (
    <button type="button" className={`orb-button orb-button--${size}`} onClick={onClick} aria-label={label}>
      <span className={cls} aria-hidden="true" />
    </button>
  );
}

const PHASES = [
  { name: 'Breathe in', seconds: 4 },
  { name: 'Breathe out', seconds: 6 },
];
const ROUNDS = 6;

/** One minute of slow breathing: in for 4, out for 6. */
export function Breathing({ onClose }) {
  const [step, setStep] = useState(0);
  const [left, setLeft] = useState(PHASES[0].seconds);
  const closeRef = useRef(null);
  const done = step >= ROUNDS * PHASES.length;
  const phase = PHASES[step % PHASES.length];

  useEffect(() => closeRef.current?.focus(), []);
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  useEffect(() => {
    if (done) return;
    const t = setTimeout(() => {
      if (left > 1) setLeft(left - 1);
      else {
        setStep(step + 1);
        setLeft(PHASES[(step + 1) % PHASES.length].seconds);
      }
    }, 1000);
    return () => clearTimeout(t);
  }, [left, step, done]);

  return (
    <div className="breathing" role="dialog" aria-modal="true" aria-label="Breathing exercise">
      <div className={`breathing__orb ${done ? '' : phase.name === 'Breathe in' ? 'is-in' : 'is-out'}`} aria-hidden="true" />
      <p className="breathing__cue" aria-live="polite">
        {done ? 'Well done. Notice how you feel now.' : phase.name}
      </p>
      {!done && (
        <p className="breathing__count">
          {left}
          <span className="visually-hidden"> seconds</span>
        </p>
      )}
      <p className="breathing__round">
        {done ? 'One minute of slow breathing.' : `Breath ${Math.floor(step / 2) + 1} of ${ROUNDS}`}
      </p>
      <button ref={closeRef} type="button" className="button button--quiet" onClick={onClose}>
        {done ? 'Close' : 'Stop'}
      </button>
    </div>
  );
}

/** Helpline numbers. Shown when the safety screen flags risk, or on request. */
export function CrisisPanel({ resources, onClose, flagged, level }) {
  const abuse = level === 'abuse';
  return (
    <section className="crisis" aria-labelledby="crisis-title" role={flagged ? 'alert' : undefined}>
      <h2 id="crisis-title">
        {abuse ? 'You deserve to be safe' : flagged ? 'Please talk to someone now' : 'Talk to a person'}
      </h2>
      <p>
        {abuse
          ? "If someone is hurting or threatening you, these services can help. They're free and available 24 hours a day."
          : flagged
          ? "If you're thinking about ending your life or hurting yourself, these people are ready to listen. It's free and confidential."
          : 'If things feel like too much, you can reach a trained person any time. It’s free and confidential.'}
      </p>
      <ul>
        {resources.map((r) => (
          <li key={r.name}>
            <span className="crisis__name">{r.name}</span>
            <a className="crisis__number" href={`tel:${r.contact.replace(/[^\d+]/g, '')}`}>
              {r.contact}
            </a>
            {r.altContact && (
              <span className="crisis__alt">
                or <a href={`tel:${r.altContact.replace(/[^\d+]/g, '')}`}>{r.altContact}</a>
              </span>
            )}
            <span className="crisis__detail">{r.detail}</span>
          </li>
        ))}
      </ul>
      {onClose && (
        <button type="button" className="button button--quiet" onClick={onClose}>
          Hide numbers
        </button>
      )}
    </section>
  );
}

/** 1–10 mood scale built from real radio buttons. */
export function MoodScale({ value, onChange, legend }) {
  const name = useId();
  return (
    <fieldset className="mood">
      <legend>{legend}</legend>
      <div className="mood__options">
        {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => (
          <label key={n} className={`mood__option${value === n ? ' is-checked' : ''}`}>
            <input type="radio" name={name} value={n} checked={value === n} onChange={() => onChange(n)} />
            <span>{n}</span>
          </label>
        ))}
      </div>
      <div className="mood__ends" aria-hidden="true">
        <span>Very low</span>
        <span>Very good</span>
      </div>
    </fieldset>
  );
}

export function formatDay(iso, withTime = false) {
  const d = new Date(iso);
  const day = d.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' });
  return withTime ? `${day}, ${d.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' })}` : day;
}
