// Shows what the knowledge search returns for sample messages, with scores.
//   node kb/probe.mjs                  run the built-in samples
//   node kb/probe.mjs "your message"   try your own
import { loadIndex, search, THRESHOLDS } from '../server/knowledge.js';

const samples = process.argv.slice(2).length
  ? process.argv.slice(2)
  : [
      'My guide said my draft was undergraduate level in front of everyone and I feel like such a failure',
      "I can't stop worrying about everything, especially at night, what if I fail my exams",
      "I just lie in bed all day, I don't feel like doing anything anymore",
      "My heart starts racing and I feel like I can't breathe, I thought I was dying",
      'I keep putting off my thesis writing and then I feel guilty',
      'Everyone in my lab is doing better than me, my parents spent so much on me',
      'My grandmother passed away last month and I keep thinking about her',
      "I snapped at my roommate again, I don't know why I get so angry",
      'I need to tell my guide I need more time but I am scared to talk to him',
      'I have no friends in this new city, I eat alone every day',
      'ok thanks',
      'Mujhe bahut tension ho rahi hai exams ki, neend nahi aa rahi',
    ];

loadIndex();
console.log('thresholds', THRESHOLDS);
for (const q of samples) {
  const ranked = await search(q);
  const cards = ranked.filter((s) => s.it.kind === 'card').slice(0, 3);
  const pass = ranked.filter((s) => s.it.kind === 'passage').slice(0, 2);
  console.log(`\n> ${q}`);
  for (const s of cards) console.log(`  card    ${s.score.toFixed(3)} (cos ${s.cos.toFixed(3)})  ${s.it.title}`);
  for (const s of pass) console.log(`  passage ${s.score.toFixed(3)} (cos ${s.cos.toFixed(3)})  ${s.it.title} p.${s.it.page}: ${s.it.text.slice(0, 90)}...`);
}
