// The way back from the privacy page (privacy.js): to the night it was opened from, named by its date, when the address carries a real date;
// else the link stays as the page has it, to the front page. Nothing from the address is put in the page but the parts of a real date.
// The tab shows that night's icon, whose mark the link carries.
//   node tests/test_privacy_back.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const SCRIPT = fs.readFileSync(new URL('../src/sound/assets/privacy.js', import.meta.url), 'utf8');

const NEWEST = ['/2026-12-23/tab-32.0123456789.png', '/2026-12-23/tab-64.0123456789.png', '/2026-12-23/tab-180.0123456789.png'];

/* The page as it was opened with this address, and how it ends. On the host lie the pictures of there. */
const open = (search, there = []) => {
  const back = {href: '/', textContent: 'Back to the edition', getAttribute: () => back.href};
  const head = [], asked = [];
  const link = (href) => ({href, remove() { head.splice(head.indexOf(this), 1); }});
  head.push(...NEWEST.map(link));
  const document = {getElementById: (id) => id === 'back' ? back : null, querySelectorAll: () => [...head], createElement: () => link(''), head: {append: (made) => head.push(made)}};
  class Image {
    set src(address) { this.address = address; asked.push(address); if (there.includes(address)) this.onload(); }
    get src() { return this.address; }
  }
  new Function('document', 'location', 'Image', SCRIPT)(document, {search}, Image);
  return {back: {href: back.href, textContent: back.textContent}, asked, icons: head.map((each) => each.href)};
};

test('a real date leads back to its night, named as the pages write dates', () => {
  assert.deepEqual(open('?from=2026-12-20').back, {href: '/2026-12-20/', textContent: 'Back to 20 December 2026'});
  assert.deepEqual(open('?from=2027-01-05').back, {href: '/2027-01-05/', textContent: 'Back to 5 January 2027'});
});

test('no date, or anything that is not a real date, leaves the way to the front page', () => {
  for (const search of ['', '?', '?from=', '?from=2026-13-40', '?from=2026-02-30', '?from=../x', '?from=<script>', '?from=%3Cscript%3E', '?from=2026-12-20x',
    '?from=2026-12-20&x=1', '?x=1&from=2026-12-20', '?from=0000-01-01', '?from=2026-1-2', '?From=2026-12-20']) {
    assert.deepEqual(open(search).back, {href: '/', textContent: 'Back to the edition'}, search);
  }
});

test('the tab shows the icon of the night that the page was opened from', () => {
  const own = '/2026-12-20/tab-64.abcdef0123.png';
  const opened = open('?from=2026-12-20&icon=abcdef0123', [own]);
  assert.deepEqual(opened.icons, [own]);
  assert.deepEqual(opened.back, {href: '/2026-12-20/', textContent: 'Back to 20 December 2026'});
});

test("the front page's icon stays when that night's is gone, or the address names none", () => {
  assert.deepEqual(open('?from=2026-12-20&icon=abcdef0123').icons, NEWEST);
  for (const search of ['', '?from=2026-12-20', '?from=2026-02-30&icon=abcdef0123']) {
    const opened = open(search);
    assert.deepEqual([opened.icons, opened.asked], [NEWEST, []], search);
  }
  for (const search of ['?from=2026-12-20&icon=', '?from=2026-12-20&icon=../../x', '?from=2026-12-20&icon=ABCDEF0123', '?from=2026-12-20&icon=abcdef01234', '?icon=abcdef0123']) {
    const opened = open(search);
    assert.deepEqual([opened.icons, opened.asked, opened.back.href], [NEWEST, [], '/'], search);
  }
});
