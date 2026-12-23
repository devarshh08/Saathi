// A small Markdown renderer for notes and replies. It builds React elements
// (never raw HTML), so nothing in a note can run as code.
import { Fragment } from 'react';

function inline(text, keyBase) {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|_[^_\s][^_]*_)/g);
  return parts.map((p, i) => {
    const key = `${keyBase}-${i}`;
    if (/^\*\*.+\*\*$/.test(p)) return <strong key={key}>{p.slice(2, -2)}</strong>;
    if (/^(\*|_).+(\*|_)$/.test(p)) return <em key={key}>{p.slice(1, -1)}</em>;
    return <Fragment key={key}>{p}</Fragment>;
  });
}

export default function Markdown({ text, headingOffset = 0, className }) {
  const lines = (text ?? '').replace(/\r/g, '').split('\n');
  const blocks = [];
  let para = [];
  let list = null;

  const flushPara = () => {
    if (para.length) blocks.push({ type: 'p', text: para.join(' ') });
    para = [];
  };
  const flushList = () => {
    if (list) blocks.push(list);
    list = null;
  };

  for (const line of lines) {
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    const item = line.match(/^\s*(?:[-*]|\d+\.)\s+(?:\[( |x|X)\]\s+)?(.*)$/);
    if (heading) {
      flushPara();
      flushList();
      blocks.push({ type: 'h', level: Math.min(heading[1].length + headingOffset, 6), text: heading[2] });
    } else if (item) {
      flushPara();
      if (!list) list = { type: 'ul', items: [] };
      list.items.push({ text: item[2], check: item[1] === undefined ? null : item[1] !== ' ' });
    } else if (!line.trim()) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  flushPara();
  flushList();

  return (
    <div className={className}>
      {blocks.map((b, i) => {
        if (b.type === 'h') {
          const H = `h${b.level}`;
          return <H key={i}>{inline(b.text, i)}</H>;
        }
        if (b.type === 'ul') {
          return (
            <ul key={i}>
              {b.items.map((it, j) => (
                <li key={j} className={it.check === null ? undefined : it.check ? 'is-done' : 'is-todo'}>
                  {inline(it.text, `${i}-${j}`)}
                </li>
              ))}
            </ul>
          );
        }
        return <p key={i}>{inline(b.text, i)}</p>;
      })}
    </div>
  );
}
