"""Tests for the goal-prompt builder (site/assets/prompt.js + template.json).

The real JS implementation is exercised under Node (same code ships to the
browser). Skipped when node is unavailable; CI runners provide it.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPT_JS = ROOT / "site" / "assets" / "prompt.js"
TEMPLATE = ROOT / "site" / "prompts" / "template.json"

RUNNER = r"""
const P = require(process.argv[2]);
const template = JSON.parse(require('fs').readFileSync(process.argv[3], 'utf8'));
function row(o) {
  return Object.assign({uid:'u', issue_date:'2023-03-09', issue_no:86,
    gazette_number:'Part VI--Section 1', category:'Notifications', department:'CLA',
    subject:'', notification_no:'', url:'', wayback_url:'', status:'live',
    reachable:true}, o);
}
const highwayRow = row({subject:'Acquisition of Lands--NOTICE UNDER SECTION 15(1) OF TAMIL NADU HIGHWAYS ACT, 2001', notification_no:'Notification No. VI(1)/172(a-5)/2023', url:'https://example.invalid/86.pdf'});
const genericRow = row({subject:'Acquisition of Lands', notification_no:'Notification No. VI(1)/172(a-2)/2023', url:'https://example.invalid/86.pdf'});
const deadRow = row({subject:'Acquisition of Lands--HIGHWAYS ACT notice', notification_no:'Notification No. VI(1)/1/2023', url:'https://example.invalid/50.pdf', wayback_url:'', status:'dead', reachable:false});
const quarryRow = row({subject:'Quarry lease renewal orders', notification_no:'Notification No. II(2)/9/2023', url:'https://example.invalid/q.pdf'});
const goal = 'I own land near Dindigul town. Is the government acquiring land for the Dindigul bypass road? Which villages and survey numbers are affected?';

let rankRows = [];
for (let i = 0; i < 11; i++) {
  rankRows.push(row({issue_date:'2023-01-' + String(i + 1).padStart(2, '0'), subject:'Acquisition of Lands--HIGHWAYS ACT notice',
    notification_no:'Notification No. VI(1)/1(a-' + i + ')/2023',
    url:'https://example.invalid/early' + i + '.pdf'}));
}
rankRows.push(row({issue_date:'2023-12-31', subject:'Dindigul bypass road land acquisition highway notification',
  notification_no:'Notification No. VI(1)/172(a-5)/2023', url:'https://example.invalid/late-but-relevant.pdf'}));
const rankChat = P.matchRows(rankRows, goal, {mode:'chat'});

let many = [highwayRow];
for (let i = 0; i < 11; i++) {
  many.push(row({subject:'Acquisition of Lands--HIGHWAYS ACT notice ' + i,
    notification_no:'Notification No. VI(1)/9(a-' + i + ')/2023',
    url:'https://example.invalid/m' + i + '.pdf'}));
}

const m = P.matchRows([highwayRow, genericRow, deadRow, quarryRow], goal, {});
const chat = P.matchRows(many, goal, {mode:'chat'});
const kw = P.matchRows([quarryRow, highwayRow], 'quarry lease renewal', {});
let kwRows = [];
for (let i = 0; i < 20; i++) {
  kwRows.push(row({subject:'Tamil Nadu gazette notification ' + i, notification_no:'Notification No. II(2)/X/' + i + '/2023', url:'https://example.invalid/kw' + i + '.pdf'}));
}
kwRows.push(row({subject:'Tamil Nadu gazette compensation for custodial death torture victims', notification_no:'Notification No. II(2)/PUB/174(a)/2023', url:'https://example.invalid/kw-target.pdf'}));
const kwScope = P.matchRows(kwRows, 'tamil nadu gazette custodial compensation', {});
const ctx = {goal: goal, match: m, language:'en', yearsLabel:'2023-2023',
  snapshot:'2026-12-13 · catalog schema v1 · prompt v1',
  catalogUrl:'https://example.invalid/artifacts/catalog.jsonl.gz'};
const promptEn = P.buildPrompt(template, ctx);
const promptTa = P.buildPrompt(template, Object.assign({}, ctx, {language:'ta'}));
const promptHarness = P.buildPrompt(template, Object.assign({}, ctx, {target:'harness', slug:'dindigul-bypass'}));
const chatMatch = P.matchRows([highwayRow, genericRow, deadRow, quarryRow], goal, {mode:'chat'});
const promptChat = P.buildPrompt(template, Object.assign({}, ctx, {target:'chat', match:chatMatch}));
let bigRows = [];
for (let i = 0; i < 55; i++) {
  bigRows.push(row({issue_date:'2023-06-15', subject:'Acquisition of Lands--HIGHWAYS ACT notice ' + i,
    notification_no:'Notification No. VI(1)/9(a-' + i + ')/2023',
    url:'https://example.invalid/big' + i + '.pdf'}));
}
const bigMatch = P.matchRows(bigRows, goal, {mode:'agentic'});
const promptHarnessBig = P.buildPrompt(template, Object.assign({}, ctx, {target:'harness', match:bigMatch}));
// 100-goal eval regressions (scripts/eval_100_goals.py):
const ordinanceClasses = P.detectClasses('Find ordinances published in 2023');
const auctionRow = row({subject:'Auction sale notice for surplus stores', notification_no:'Notification No. II(2)/FIN/9/2024', url:'https://example.invalid/auction.pdf'});
const auctionMatch = P.matchRows([auctionRow, quarryRow], 'Find auction notices in 2024', {});
let denseRows = [];
for (let i = 0; i < 20; i++) {
  for (let j = 0; j < 10; j++) {
    denseRows.push(row({subject:'Court notification ' + i + '-' + j,
      notification_no:'Notification No. II(2)/CRT/' + '9'.repeat(180) + i + '-' + j + '/2023',
      url:'https://example.invalid/dense' + i + '.pdf'}));
  }
}
const denseMatch = P.matchRows(denseRows, 'Find court notifications in 2023', {mode:'agentic'});
const promptDense = P.buildPrompt(template, Object.assign({}, ctx, {target:'harness', goal:'Find court notifications in 2023', match:denseMatch}));
// Unreachable rows must identify the document (notif no + subject), not just URL.
const unreachText = P.unreachableMarkdown([deadRow]);
// Strict-AND cliff: only 1 row has both tokens; comp-only rows must survive via relaxed.
let compRows = [row({subject:'Compensation to victims of custodial death', notification_no:'Notification No. II(2)/PUB/174(a)/2023', url:'https://example.invalid/comp-victims.pdf'})];
for (let i = 0; i < 6; i++) {
  compRows.push(row({subject:'Compensation award for land ' + i, notification_no:'Notification No. VI(1)/9(' + i + ')/2024', url:'https://example.invalid/comp' + i + '.pdf'}));
}
for (let i = 0; i < 30; i++) {
  compRows.push(row({subject:'Quarry lease order ' + i, notification_no:'Notification No. II(2)/Q/' + i + '/2024', url:'https://example.invalid/filler' + i + '.pdf'}));
}
const compMatch = P.matchRows(compRows, 'Find compensation to victims notifications since 2024', {});
const out = {
  classes: P.detectClasses(goal),
  terms: P.extractTerms(goal),
  method: m.method, matched: m.stats.matched,
  promptNotifications: m.candidates.map(r => r.notification_no),
  unreachable: m.unreachable.length,
  chatPdfs: chat.stats.pdfsInPrompt, chatTruncated: chat.stats.truncated,
  kwMethod: kw.method, kwMatched: kw.stats.matched,
  kwScopeMatched: kwScope.stats.matched,
  kwScopeTarget: kwScope.candidates.some(r => (r.url || '').indexOf('kw-target') !== -1),
  promptEn: promptEn, promptTa: promptTa, promptHarness: promptHarness, promptChat: promptChat,
  promptHarnessBig: promptHarnessBig,
  rankIncluded: rankChat.candidates.map(r => r.url),
  csv: P.candidatesToCsv(m.candidates),
  jsonl: P.candidatesToJsonl(m.candidates),
  tsv: P.candidatesToTsv(m.candidates),
  md: P.candidatesMarkdown(m.candidates),
  slug: P.slugify(goal),
  ordinanceClasses: ordinanceClasses,
  auctionClasses: P.detectClasses('Find auction notices in 2024'),
  auctionMatched: auctionMatch.stats.matched,
  taActsClasses: P.detectClasses('சட்டங்கள் 2024 அறிவிப்புகள்'),
  taApptClasses: P.detectClasses('நியமனம் அறிவிப்புகள் 2025'),
  taGoClasses: P.detectClasses('அரசாணை எண் 116'),
  stopwordMatched: P.matchRows([highwayRow, quarryRow], 'the and or of is are was were to in on at by', {}).stats.matched,
  awardGroups: P.queryGroups('Find award notifications since 2023'),
  densePdfs: denseMatch.stats.pdfsInPrompt,
  promptDenseFileMode: promptDense.indexOf('CANDIDATE NOTIFICATIONS (in files, not pasted') !== -1,
  promptDenseLen: promptDense.length,
  unreachText: unreachText,
  compMatched: compMatch.stats.matched,
  tenderTaGroups: P.queryGroups('டெண்டர் அறிவிப்புகள் 2024')
};
console.log(JSON.stringify(out));
"""


class TestTemplate(unittest.TestCase):
    def test_template_shape(self):
        tpl = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        self.assertGreaterEqual(tpl["prompt_version"], 1)
        for key in ("role", "goal", "scope", "data_note", "procedure",
                    "run_block", "fallback", "candidates_intro", "rules",
                    "harness_header", "harness_workspace", "harness_script", "chat_note",
                    "prefilter_note"):
            self.assertIn(key, tpl["sections"], key)
            self.assertTrue(tpl["sections"][key].strip(), key)
        body = json.dumps(tpl["sections"])
        for ph in tpl["placeholders"]:
            self.assertIn(ph, body, ph)
        self.assertIn("en", tpl["sections"]["language"])
        self.assertIn("ta", tpl["sections"]["language"])


class TestPromptJS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            raise unittest.SkipTest("node not available")
        cls._tmp = tempfile.TemporaryDirectory()
        runner = Path(cls._tmp.name) / "run.js"
        runner.write_text(RUNNER, encoding="utf-8")
        proc = subprocess.run(
            ["node", str(runner), str(PROMPT_JS), str(TEMPLATE)],
            capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError(f"node runner failed: {proc.stderr}")
        cls.r = json.loads(proc.stdout)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_terms_and_classes(self):
        self.assertEqual(self.r["classes"], ["acquisition", "highway"])
        for t in ("land", "dindigul", "bypass"):
            self.assertIn(t, self.r["terms"])
        self.assertNotIn("the", self.r["terms"])

    def test_complete_scope_not_ranked(self):
        # Eval finding: subjects are generic/inconsistent, so class scope is
        # a UNION (recall beats precision) — the acquisition-only row that
        # shares the PDF must be included too, dead rows partitioned out.
        self.assertEqual(self.r["method"], "class-scope")
        self.assertEqual(len(self.r["promptNotifications"]), 2)
        self.assertTrue(any("172(a-5)" in n for n in self.r["promptNotifications"]))
        self.assertEqual(self.r["unreachable"], 1)

    def test_chat_cap(self):
        self.assertEqual(self.r["chatPdfs"], 10)
        self.assertTrue(self.r["chatTruncated"])

    def test_keyword_df_filter(self):
        # Common tokens (tamil/nadu/gazette in >25% of rows) must not explode
        # the scope: only the custodial-compensation row survives.
        self.assertEqual(self.r["kwScopeMatched"], 1)
        self.assertTrue(self.r["kwScopeTarget"])

    def test_keyword_fallback(self):
        self.assertIn(self.r["kwMethod"], ("keyword", "keyword-relaxed"))
        self.assertEqual(self.r["kwMatched"], 1)

    def test_prompt_contract_en(self):
        p = self.r["promptEn"]
        self.assertIn("Dindigul bypass road", p)
        self.assertIn("Trust the document", p)
        self.assertIn("pdftotext -layout", p)
        self.assertIn("related but excluded", p)
        self.assertIn("Searched:", p)
        self.assertIn("catalog.jsonl.gz", p)
        self.assertIn("Respond in English", p)
        self.assertIn("172(a-5)", p)
        self.assertNotIn("{{", p)

    def test_prompt_tamil_answer_english_body(self):
        p = self.r["promptTa"]
        self.assertIn("தமிழ்", p)
        self.assertIn("verbatim", p)
        self.assertIn("Trust the document", p)  # prompt body stays English

    def test_harness_target_shape(self):
        p = self.r["promptHarness"]
        self.assertTrue(p.startswith("---"))
        self.assertIn("name: tn-gazette-dindigul-bypass", p)
        self.assertIn("SKILL.md", p)
        self.assertIn("fetch.sh", p)
        self.assertIn("MODE: AGENT HARNESS", p)
        self.assertNotIn("{{", p)

    def test_chat_target_shape(self):
        p = self.r["promptChat"]
        self.assertIn("MODE: CHAT", p)
        self.assertIn("WORKING WITHOUT A SHELL", p)
        self.assertNotIn("pdftotext", p)
        self.assertNotIn("curl", p)
        self.assertNotIn("{{", p)

    def test_prefilter_and_ranking(self):
        # Metadata-first funnel is present for shell targets, absent for chat.
        self.assertIn("METADATA FIRST", self.r["promptHarness"])
        self.assertIn("candidates.jsonl", self.r["promptHarness"])
        self.assertIn("catalog/manifest.json", self.r["promptHarness"])
        self.assertNotIn("METADATA FIRST", self.r["promptChat"])
        # Truncation keeps the goal-term-rich PDF and drops two generic ones.
        self.assertIn("https://example.invalid/late-but-relevant.pdf", self.r["rankIncluded"])
        self.assertEqual(len(self.r["rankIncluded"]), 10)
        self.assertLess(len(set(self.r["rankIncluded"])), 12)

    def test_harness_large_scope_uses_files(self):
        p = self.r["promptHarnessBig"]
        self.assertIn("CANDIDATE NOTIFICATIONS (in files, not pasted", p)
        self.assertIn("candidates.jsonl", p)
        self.assertLess(len(p), 20000)

    def test_eval100_regressions(self):
        # Ordinance-only goals missed the acts class (goal regex typo).
        self.assertIn("acts", self.r["ordinanceClasses"])
        # Auction is a first-class scope now, not a keyword accident.
        self.assertIn("auction", self.r["auctionClasses"])
        self.assertEqual(self.r["auctionMatched"], 1)
        # Tamil suffixed forms: சட்டங்கள் (plural), நியமனம், அரசாணை.
        self.assertIn("acts", self.r["taActsClasses"])
        self.assertIn("appointment", self.r["taApptClasses"])
        self.assertIn("government-order", self.r["taGoClasses"])
        # Stopword-only and year/generic tokens must not fabricate a scope.
        self.assertEqual(self.r["stopwordMatched"], 0)
        flat = [w for g in self.r["awardGroups"] for w in g]
        self.assertIn("award", flat)
        for junk in ("find", "notifications", "since", "2023"):
            self.assertNotIn(junk, flat)
        # Dense inline scope switches to sidecar files on rendered size.
        self.assertLessEqual(self.r["densePdfs"], 50)
        self.assertTrue(self.r["promptDenseFileMode"])
        self.assertLess(self.r["promptDenseLen"], 20000)
        # Strict-AND cliff + Tamil tender transliteration.
        self.assertEqual(self.r["compMatched"], 7)
        flat_ta = [w for g in self.r["tenderTaGroups"] for w in g]
        self.assertIn("tender", flat_ta)
        # Unreachable listing names the document for corroboration.
        self.assertIn("VI(1)/1/2023", self.r["unreachText"])
        self.assertIn("HIGHWAYS ACT", self.r["unreachText"])

    def test_sidecar_download_names_match_prompt(self):
        # The harness fetch.sh reads candidates.tsv beside the prompt; the
        # builder must download under exactly that name.
        goal_js = (ROOT / "site" / "assets" / "goal.js").read_text(encoding="utf-8")
        self.assertIn("download('candidates.tsv'", goal_js)
        self.assertIn("download('candidates.jsonl'", goal_js)
        tpl = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        self.assertNotIn("93 PDFs", json.dumps(tpl["sections"]))
        self.assertIn("dirname", tpl["sections"]["harness_script"])

    def test_exports(self):
        self.assertIn("172(a-5)", self.r["csv"])
        self.assertIn('"notification_no"', self.r["jsonl"])
        self.assertIn("172(a-5)", self.r["jsonl"])
        self.assertIn("https://example.invalid/86.pdf\t", self.r["tsv"])
        self.assertIn("PDF 1", self.r["md"])
        self.assertTrue(self.r["slug"].startswith("i-own-land-near-dindigul"))


if __name__ == "__main__":
    unittest.main()
