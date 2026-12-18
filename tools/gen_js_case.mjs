// Generates the case-folding tables that JavaScript regular expressions use
// with the `i` flag, straight from the running engine, so the analysis can
// mirror the engine exactly. Run: node tools/gen_js_case.mjs > src/regex_proof/data/js_case.json
//
// non_u: Canonicalize() without the u flag (ECMA-262 22.2.2.7.3): the
//        character's toUpperCase() when that is one code unit and does not
//        map a non-ASCII character to ASCII. Stored only where it differs.
// u:     equivalence classes of /…/iu (simple case folding). Classes are found
//        by grouping each code point with its single-code-point lower and
//        upper case forms, then split exactly with the engine's own matcher.
const nonU = {};
for (let c = 0; c <= 0xffff; c++) {
  const s = String.fromCharCode(c);
  const up = s.toUpperCase();
  if (up.length !== 1) continue;
  const cu = up.charCodeAt(0);
  if (c >= 128 && cu < 128) continue;
  if (cu !== c) nonU[c] = cu;
}
// union-find over code points linked by single-code-point case mappings
const parent = new Map();
const find = (x) => { while (parent.has(x) && parent.get(x) !== x) x = parent.get(x); return x; };
const union = (a, b) => { const ra = find(a), rb = find(b); if (ra !== rb) parent.set(Math.max(ra, rb), Math.min(ra, rb)); if (!parent.has(Math.min(ra, rb))) parent.set(Math.min(ra, rb), Math.min(ra, rb)); };
for (let c = 0; c <= 0x10ffff; c++) {
  if (c >= 0xd800 && c <= 0xdfff) continue;
  const s = String.fromCodePoint(c);
  for (const t of [s.toLowerCase(), s.toUpperCase()]) {
    const cps = [...t];
    if (cps.length === 1) { const d = cps[0].codePointAt(0); if (d !== c) union(c, d); }
  }
}
const families = new Map();
for (const x of parent.keys()) { const r = find(x); if (!families.has(r)) families.set(r, []); families.get(r).push(x); }
const classes = [];
const esc = (c) => '\\u{' + c.toString(16) + '}';
for (const fam of families.values()) {
  fam.sort((a, b) => a - b);
  const seen = new Set();
  for (const a of fam) {
    if (seen.has(a)) continue;
    const re = new RegExp('^' + esc(a) + '$', 'iu');
    const cls = fam.filter((b) => re.test(String.fromCodePoint(b)));
    cls.forEach((b) => seen.add(b));
    if (cls.length > 1) classes.push(cls);
  }
}
classes.sort((a, b) => a[0] - b[0]);
process.stdout.write(JSON.stringify({ engine: 'node ' + process.version, unicode: process.versions.unicode, non_u: nonU, u: classes }));
