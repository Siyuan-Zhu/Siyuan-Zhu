// The way back from the privacy page (privacy.js): to the night it was opened from, named by its date, when the address carries a real date;
// else the link stays as the page has it, to the front page. Nothing from the address is put in the page but the parts of a real date.
//   node tests/test_privacy_back.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const SCRIPT = fs.readFileSync(new URL('../src/sound/assets/privacy.js', import.meta.url), 'utf8');

const open = (search) => {
  const back = {href: '/', textContent: 'Back to the edition'};
  const document = {getElementById: (id) => id === 'back' ? back : null};
  new Function('document', 'location', SCRIPT)(document, {search});
  return back;
};

test('a real date leads back to its night, named as the pages write dates', () => {
  assert.deepEqual({...open('?from=2026-12-20')}, {href: '/2026-12-20/', textContent: 'Back to 20 December 2026'});
  assert.deepEqual({...open('?from=2027-01-05')}, {href: '/2027-01-05/', textContent: 'Back to 5 January 2027'});
});

test('no date, or anything that is not a real date, leaves the way to the front page', () => {
  for (const search of ['', '?', '?from=', '?from=2026-13-40', '?from=2026-02-30', '?from=../x', '?from=<script>', '?from=%3Cscript%3E', '?from=2026-12-20x',
    '?from=2026-12-20&x=1', '?x=1&from=2026-12-20', '?from=0000-01-01', '?from=2026-1-2', '?From=2026-12-20']) {
    assert.deepEqual({...open(search)}, {href: '/', textContent: 'Back to the edition'}, search);
  }
});
