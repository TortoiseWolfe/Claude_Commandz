#!/usr/bin/env python3
"""Tests for the sender-"we" check. Run: python3 test_email_voice_check.py"""
import re, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import email_voice_check as v

CLIENT = "We recommend leaving them off. What we'll do, free: a daily check that tells us when it breaks.\nJon"


class SenderWe(unittest.TestCase):
    def test_client_sentence_fails_strict(self):
        for r in ('gail', 'marcie', 'schlajo', 'someone-new'):
            res = v.detect_llm_signals(CLIENT, strict=True, recipient=r)
            self.assertEqual(res['verdict'], 'FAIL', r)
            self.assertTrue(any(c == 'sender_we' for c, _ in res['house']), r)

    def test_unnamed_recipient_fails(self):
        res = v.detect_llm_signals(CLIENT, strict=True, recipient='greg', recipient_explicit=False)
        self.assertEqual(res['verdict'], 'FAIL')

    def test_coop_is_warning_only(self):
        for r in ('greg', 'william', 'devops'):
            res = v.detect_llm_signals(CLIENT, strict=True, recipient=r)
            self.assertFalse(any(c == 'sender_we' for c, _ in res['house']), r)
            self.assertTrue(res['warnings'], r)

    def test_quoted_ignored(self):
        t = '> We need our site back, tell us when.\nOn it, I\'ll look today.\nJon'
        self.assertEqual(v.sender_we(t), [])
        self.assertEqual(v.detect_llm_signals(t, recipient='gail')['house'], [])

    def test_clients_own_words_in_quotes_ignored(self):
        t = 'You said "we want it fast" and I agree.\nJon'
        self.assertEqual(v.sender_we(t), [])

    def test_i_form_passes(self):
        t = "I recommend leaving them off. I'll set up a daily check that tells me when it breaks.\nJon"
        self.assertEqual(v.sender_we(t), [])

    def test_let_us_and_suggestion(self):
        hits = v.sender_we("Let us start Monday.\nJon")
        self.assertEqual([h[1] for h in hits], ['let me'])


GREG_REPLY = """> 1. Is the staging site back up?
Yes, it came back at 9am and I checked the login.
> 2. Did the backup run?
Yes. The last copy is from last night, 2.1 GB.
The cert renewed on its own, so there is no answer needed.
Jon"""


class PromisesFutureWork(unittest.TestCase):
    def phrases(self, text):
        return [h[0].lower() for h in v.promises_future_work(text)]

    def test_each_phrase_hits(self):
        for s in ("I'll send it.", "I will send it.", "I can set that up.", "I could set that up.",
                  "I'd be happy to look.", "Happy to look.", "A fuller comparison, if you want it.",
                  "If you'd like, a demo.", "We plan to move it.", "Planning to move it.",
                  "It lands soon.", "Done next week.", "It is going to change.", "One option I offer."):
            self.assertTrue(v.promises_future_work(s + "\nJon"), s)

    def test_strict_fails_and_explains(self):
        res = v.detect_llm_signals("A fuller comparison if you want it.\nJon", strict=True, recipient='gail')
        self.assertEqual(res['verdict'], 'FAIL')
        msgs = [m for c, m in res['matches'] if c == 'promises_future_work']
        self.assertTrue(msgs and 'do the work first, or cut the line' in msgs[0])

    def test_not_checked_without_strict(self):
        res = v.detect_llm_signals("I could set that up.\nJon", strict=False, recipient='gail')
        self.assertFalse(any(c == 'promises_future_work' for c, _ in res['matches']))

    def test_quoted_lines_skipped(self):
        self.assertEqual(v.promises_future_work("> I'll send it soon, if you want.\nDone.\nJon"), [])

    def test_questions_to_reader_skipped(self):
        self.assertEqual(v.promises_future_work("Can you send the file soon?\nCould you check?\nJon"), [])

    def test_offer_in_question_form_hits(self):
        self.assertTrue(v.promises_future_work("Want a plan to move Nextcloud to 35?\nJon"))

    def test_next_weeks_call_is_a_reference(self):
        self.assertEqual(v.promises_future_work("Can she join next week's call?\nI'd like her on next week's call.\nJon"), [])

    def test_his_verbatim_words_skipped(self):
        self.assertEqual(v.promises_future_work("Jon: I'll be there soon.\nThe fix is live."), [])
        self.assertEqual(v.promises_future_work('He wrote "I\'ll send it" and it arrived.\nJon'), [])

    def test_cant_is_not_an_offer(self):
        self.assertEqual(v.promises_future_work("I can't reach the server.\nJon"), [])

    def test_present_ability_and_conditional_are_not_offers(self):
        for text in ("I can hear you.", "If I can catch up, that helps."):
            self.assertFalse(v.promises_future_work(text), text)

    def test_greg_reply_passes_strict(self):
        res = v.detect_llm_signals(GREG_REPLY, strict=True, recipient='greg', is_reply=True, html=GOOD_SHAPE)
        self.assertFalse(any(c == 'promises_future_work' for c, _ in res['matches']))
        self.assertEqual(res['verdict'], 'PASS', res['matches'])


class OpenWorkHold(unittest.TestCase):
    def test_each_phrase_hits(self):
        for s in ("Two items are still open.", "That is not yet built.", "Next up is the backup.",
                  "We plan a rebuild.", "It is on my list.", "I haven't finished the import.",
                  "I'll get to the cert."):
            self.assertTrue(v.open_work_hits(s + "\nJon"), s)

    def test_strict_holds_and_explains(self):
        res = v.detect_llm_signals("The cert fix is still open.\nJon", strict=True, recipient='gail')
        self.assertEqual(res['verdict'], 'FAIL')
        msgs = [m for c, m in res['matches'] if c == 'open_work']
        self.assertTrue(msgs and 'HOLD' in msgs[0] and 'Do it first' in msgs[0])

    def test_not_checked_without_strict(self):
        res = v.detect_llm_signals("Still open.\nWhat is the date?\nJon", strict=False, recipient='gail')
        self.assertFalse(any(c in ('open_work', 'question_to_reader') for c, _ in res['matches']))

    def test_quoted_and_his_words_skipped(self):
        self.assertEqual(v.open_work_hits("> It is still open.\nJon: not yet.\nDone."), [])

    def test_question_to_reader_holds(self):
        res = v.detect_llm_signals("Which version does the host run?\nJon", strict=True, recipient='gail')
        self.assertEqual(res['verdict'], 'FAIL')
        msgs = [m for c, m in res['matches'] if c == 'question_to_reader']
        self.assertTrue(msgs and 'research and decide it ourselves' in msgs[0])

    WAIVER = ('What name should go on the invoice::asked Gail in her 15 Oct mail; the invoice name '
              'is not in any record we hold')

    def _waiver(self, value=None):
        return v.parse_waiver(self.WAIVER if value is None else value)[0]

    def _cli(self, text, *extra):
        import subprocess, tempfile
        # 28 Nov 2026: every outward draft needs its HTML body checked, so these voice tests hand the CLI a plain good one.
        with tempfile.TemporaryDirectory() as d:
            html = Path(d) / 'body.html'
            html.write_text(HOUSE_CARD_BODY)
            return subprocess.run([sys.executable, str(Path(v.__file__)), '--stdin', '--strict',
                                   '--recipient', 'gail', '--html', str(html), *extra],
                                  input=text, capture_output=True, text=True)

    def test_waiver_clears_only_its_own_question(self):
        text = "What name should go on the invoice?\nDoes Resend show the domain as verified?\nJon"
        res = v.detect_llm_signals(text, strict=True, recipient='gail', waivers=[self._waiver()])
        held = [m for c, m in res['matches'] if c == 'question_to_reader']
        self.assertEqual(len(held), 1)
        self.assertIn('Resend', held[0])
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertEqual([q for q, _ in res['kept_questions']], ['What name should go on the invoice?'])

    def test_waiver_alone_passes_a_single_question(self):
        res = v.detect_llm_signals("What name should go on the invoice?\nJon", strict=True,
                                   recipient='gail', waivers=[self._waiver()])
        self.assertFalse(any(c == 'question_to_reader' for c, _ in res['matches']))

    def test_waiver_matches_by_contains_and_ignores_case(self):
        waiver = self._waiver('SHOULD GO ON THE INVOICE::asked Gail in her 15 Oct mail; no record holds it')
        res = v.detect_llm_signals("What name should go on the invoice?\nJon", strict=True,
                                   recipient='gail', waivers=[waiver])
        self.assertFalse(any(c == 'question_to_reader' for c, _ in res['matches']))

    def test_waiver_matching_no_question_fails(self):
        res = v.detect_llm_signals("The invoice is attached.\nJon", strict=True, recipient='gail',
                                   waivers=[self._waiver()])
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertTrue(any(c == 'question_waiver_unused' for c, _ in res['matches']))

    def test_bare_flag_fails_with_the_new_form(self):
        run = self._cli("Greg, does Resend show the domain as verified?\n", '--only-they-know')
        self.assertEqual(run.returncode, 2)
        self.assertIn('one question at a time', run.stdout)
        self.assertNotIn('Verdict: PASS', run.stdout)

    def test_flag_without_reason_fails(self):
        run = self._cli("Greg, does Resend show the domain as verified?\n", '--only-they-know', 'Greg, does Resend')
        self.assertEqual(run.returncode, 2)
        self.assertIn('one question at a time', run.stdout)

    def test_short_reason_fails(self):
        run = self._cli("Greg, does Resend show the domain as verified?\n",
                        '--only-they-know', 'Greg, does Resend::I checked it')
        self.assertEqual(run.returncode, 2)
        self.assertIn('at least 25', run.stdout)

    def test_stock_phrase_reason_fails(self):
        for reason in ('only they know the answer to this', 'Only the reader can answer, only they know.'):
            err = v.parse_waiver(f'Greg, does Resend::{reason}')[1]
            self.assertIsNotNone(err, reason)
            self.assertIn('stock phrase', err)

    def test_valid_waiver_passes_and_prints_kept_question_line(self):
        reason = 'Resend dashboard showed no such record and only Greg holds the registrar login'
        run = self._cli("Greg, does the registrar still list the old address?\n",
                        '--only-they-know', f'Greg, does the registrar::{reason}')
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn('Verdict: PASS', run.stdout)
        self.assertIn(f'kept question: Greg, does the registrar still list the old address? | checked: {reason}',
                      run.stdout)

    def test_pass_with_no_kept_question_prints_no_kept_line(self):
        run = self._cli("The invoice is attached.\n")
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertNotIn('kept question', run.stdout)

    def test_each_flag_waives_its_own_question(self):
        text = "Greg, does the registrar still list the old address?\nIs the calendar feed a plain file?\n"
        r1 = 'Greg, does the registrar::registrar login is Greg only; the public lookup shows nothing'
        r2 = 'the calendar feed::fetched the feed URL, it needs a member sign-in we lack'
        run = self._cli(text, '--only-they-know', r1, '--only-they-know', r2)
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertEqual(run.stdout.count('kept question:'), 2)

    def test_quoted_question_is_not_asked(self):
        res = v.detect_llm_signals("> Which version does the host run?\nVersion 35, checked today.\nJon",
                                   strict=True, recipient='gail')
        self.assertFalse(any(c == 'question_to_reader' for c, _ in res['matches']))


# A short good body inside the house card (a container with an inline style, 600 px wide), for the CLI voice tests.
HOUSE_CARD_BODY = ('<div style="max-width: 600px; margin: 0 auto; background-color: #ffffff; padding: 24px;">'
                   '<p>Pat,</p><p>Short note.</p><p>Jon</p></div>')

# Synthetic mail only: no real client text lives in this file.
OLD_SHAPE = ('<div dir="auto">Pat,<br/><br/>One reply.<br/><br/>Widget repairs<br/><br/>'
             '- Fixed the first widget.<br/>- Fixed the second widget.<br/><br/>'
             'Gadget parts<br/><br/>The notes page is at<br/>wiki.example.digital/f/12<br/><br/>Jon</div>')
GOOD_SHAPE = ('<p>Pat,</p><p>One reply.</p><h2>Widget repairs</h2><ul><li>Fixed the first widget.</li>'
              '<li>Fixed the second widget.</li></ul><h2>Gadget parts</h2><p>The notes page:</p>'
              '<p><b><a href="https://wiki.example.digital/f/12">Gadget notes</a></b></p><p>Jon</p>')
QUOTE_TAIL = ('<br><div class="gmail_extra"><div>On Wed, Oct 21, 2026 12:44 PM, Pat &lt;pat@example.digital&gt; wrote:<br>'
              '<blockquote class="gmail_quote">%s</blockquote></div></div>')
OLD_QUOTED = ('<p>- a typed bullet</p><p>**bold**</p><p># heading</p><p>See https://example.com/a and wiki.example.digital/x</p>'
              '<p>Alpha topic here</p><p>Beta topic here</p>')


def fmt_cats(html, recipient='greg'):
    res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient=recipient, html=html)
    return [c for c, _ in res['house'] if c.startswith('format_')], res


class CoopHtmlFormat(unittest.TestCase):
    def test_old_shape_fails_and_names_the_fix(self):
        cats, res = fmt_cats(OLD_SHAPE)
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertEqual(sorted(cats), ['format_bullets', 'format_headings', 'format_links'])
        text = ' '.join(m for _, m in res['house'])
        self.assertIn('<ul><li>', text)
        self.assertIn('<h2>', text)
        self.assertIn('<b><a href=', text)

    def test_devops_list_is_gated_too(self):
        cats, _ = fmt_cats(OLD_SHAPE, recipient='devops')
        self.assertIn('format_bullets', cats)

    def test_good_17_oct_shape_passes(self):
        cats, _ = fmt_cats(GOOD_SHAPE)
        self.assertEqual(cats, [])

    def test_markdown_symbols_fail(self):
        cats, _ = fmt_cats('<p>Pat,</p><p>**Done** today.</p><p># Notes</p><p>Jon</p>')
        self.assertIn('format_markdown', cats)

    def test_non_bold_anchor_fails(self):
        cats, res = fmt_cats('<p>Pat,</p><p>See <a href="https://example.com/a">the page</a>.</p><p>Jon</p>')
        self.assertIn('format_links', cats)
        self.assertIn('not bold', ' '.join(m for _, m in res['house']))

    def test_bold_anchor_passes_either_nesting(self):
        for body in ('<b><a href="https://wiki.example.digital/f/12">Notes</a></b>',
                     '<a href="https://wiki.example.digital/f/12"><strong>Notes</strong></a>'):
            cats, _ = fmt_cats('<p>Pat,</p><p>%s</p><p>Jon</p>' % body)
            self.assertEqual(cats, [], body)

    def test_bare_address_fails_even_in_bold(self):
        for body in ('wiki.example.digital/f/12', '<b>wiki.example.digital/f/12</b>', 'https://example.com/a'):
            cats, res = fmt_cats('<p>Pat,</p><p>See %s</p><p>Jon</p>' % body)
            self.assertIn('format_links', cats, body)
            self.assertIn('<b><a href=', ' '.join(m for _, m in res['house']))

    def test_anchor_without_https_href_fails(self):
        for href in ('wiki.example.digital/f/12', 'javascript:void(0);', '//wiki.example.digital', '#', ''):
            cats, res = fmt_cats('<p>Pat,</p><p><b><a href="%s">Notes</a></b></p><p>Jon</p>' % href)
            self.assertIn('format_links', cats, href)
            self.assertIn('https://', ' '.join(m for _, m in res['house']))

    def test_email_addresses_are_not_links_to_make(self):
        cats, _ = fmt_cats('<p>Pat,</p><p>Write to pat@example.digital or <a href="mailto:pat@example.digital">her</a>.</p><p>Jon</p>')
        self.assertEqual(cats, [])

    def test_quoted_old_format_below_wrote_line_passes(self):
        cats, _ = fmt_cats(GOOD_SHAPE + '<br><div>On Wed, Oct 21, 2026 12:44 PM, Pat wrote:</div>' + OLD_QUOTED)
        self.assertEqual(cats, [])

    def test_quoted_old_format_in_blockquote_passes(self):
        cats, _ = fmt_cats(GOOD_SHAPE + QUOTE_TAIL % OLD_QUOTED)
        self.assertEqual(cats, [])

    def test_gt_quoted_points_pass(self):
        cats, _ = fmt_cats('<p>Pat,</p><p>&gt; - old bullet</p><p>&gt; see https://example.com</p><p>Yes.</p><p>Jon</p>')
        self.assertEqual(cats, [])

    def test_single_title_line_is_not_a_sectioned_letter(self):
        cats, _ = fmt_cats('<p>Pat,</p><p>Widget repairs</p><p>All fixed.</p><p>Jon</p>')
        self.assertEqual(cats, [])

    def test_every_outward_recipient_gets_the_full_format_check(self):
        # 28 Nov 2026: --recipient pat_example skipped the standard format on a client email. Every outward draft gets it.
        for r in ('william', 'gail', 'schlajo', 'pat_example'):
            cats, res = fmt_cats(OLD_SHAPE, recipient=r)
            self.assertEqual(sorted(cats), ['format_bullets', 'format_headings', 'format_links'], r)
            self.assertEqual(res['verdict'], 'FAIL', r)
            self.assertFalse(any(c == 'format_unchecked' for c, _ in res['warnings']), r)
            cats, _ = fmt_cats(GOOD_SHAPE, recipient=r)
            self.assertEqual(cats, [], r)

    def test_other_recipients_quote_is_excluded_from_links(self):
        cats, _ = fmt_cats(GOOD_SHAPE + QUOTE_TAIL % OLD_QUOTED, recipient='gail')
        self.assertEqual(cats, [])

    def test_ticket_in_words_fails_for_everyone(self):
        body = '<p>Pat,</p><p>Both are on the list, as cd-nextcloud issue 18 and PR 24.</p><p>Jon</p>'
        for r in ('greg', 'gail', 'william'):
            cats, res = fmt_cats(body, recipient=r)
            refs = [m for c, m in res['house'] if c == 'unlinked_ref']
            self.assertEqual(len(refs), 2, r)
            text = ' '.join(refs)
            self.assertIn('issue 18', text, r)
            self.assertIn('PR 24', text, r)
        for ref in ('Deck card 16', '#312', 'owner/repo#12', 'pull request 9'):
            html = '<p>Pat,</p><p>See %s today.</p><p>Jon</p>' % ref
            res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient='gail', html=html)
            self.assertTrue(any(c == 'unlinked_ref' for c, _ in res['house']), ref)

    def test_linked_or_quoted_ticket_passes(self):
        linked = '<p>Pat,</p><p>See <b><a href="https://github.com/o/r/issues/18">cd-nextcloud issue 18</a></b>.</p><p>Jon</p>'
        self.assertEqual(fmt_cats(linked, recipient='gail')[0], [])
        quoted = '<p>Pat,</p><blockquote>is issue 18 done?</blockquote><p>Yes, all of it.</p><p>Jon</p>'
        self.assertEqual(fmt_cats(quoted, recipient='gail')[0], [])
        for words in ('three issues', 'page 2 of 3', 'it costs $12'):
            cats, _ = fmt_cats('<p>Pat,</p><p>There are %s left.</p><p>Jon</p>' % words, recipient='gail')
            self.assertEqual(cats, [], words)

    def test_many_topics_without_headings_fail(self):
        pairs = ''.join('<blockquote>point %d?</blockquote><p>Answer %d is here.</p>' % (i, i) for i in range(3))
        cats, res = fmt_cats('<p>Greg,</p>' + pairs + '<p>Jonathan</p>')
        self.assertIn('format_headings', cats)
        self.assertIn('<h2>', ' '.join(m for _, m in res['house']))
        wall = '<p>Greg,</p>' + ''.join('<p>Paragraph %d says a thing.</p>' % i for i in range(8)) + '<p>Jon</p>'
        self.assertIn('format_headings', fmt_cats(wall)[0])
        self.assertIn('format_headings', fmt_cats('<p>Greg,</p>' + pairs + '<p>Jonathan</p>', recipient='gail')[0])

    def test_many_topics_with_headings_or_list_pass(self):
        headed = '<p>Greg,</p>' + ''.join('<h2>Topic %d</h2><blockquote>point %d?</blockquote><p>Answer %d.</p>'
                                          % (i, i, i) for i in range(3)) + '<p>Jonathan</p>'
        self.assertEqual(fmt_cats(headed)[0], [])
        short = '<p>Greg,</p><blockquote>one?</blockquote><p>Yes.</p><blockquote>two?</blockquote><p>No.</p><p>Jon</p>'
        self.assertEqual(fmt_cats(short)[0], [])
        self.assertEqual(fmt_cats(GOOD_SHAPE + QUOTE_TAIL % ('<blockquote>a</blockquote>' * 4))[0], [])

    def test_plain_text_without_html_is_unchanged(self):
        res = v.detect_llm_signals("Pat,\n- a typed bullet\nJon", recipient='gail')
        self.assertFalse([c for c, _ in res['house'] if c.startswith('format_')])

    def test_greg_without_html_warns_not_fails(self):
        res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient='greg')
        self.assertTrue(any(c == 'format_unchecked' for c, _ in res['warnings']))
        self.assertFalse([c for c, _ in res['house'] if c.startswith('format_')])

    def test_greg_without_html_fails_under_strict_and_names_the_flag(self):
        for r in ('greg', 'devops'):
            res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient=r, strict=True)
            msgs = [m for c, m in res['house'] if c == 'format_unchecked']
            self.assertEqual(len(msgs), 1, r)
            self.assertIn('--html', msgs[0])
            self.assertEqual(res['verdict'], 'FAIL', r)
            self.assertFalse(any(c == 'format_unchecked' for c, _ in res['warnings']), r)

    def test_outward_recipient_without_html_is_refused_under_strict(self):
        # The miss of 28 Nov: a plain-text body with --recipient <client> passed. It is refused now, as for Greg.
        for r in ('gail', 'pat_example', 'someone-new', 'william'):
            res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient=r, strict=True)
            msgs = [m for c, m in res['house'] if c == 'format_unchecked']
            self.assertEqual(len(msgs), 1, r)
            self.assertIn('--html', msgs[0])
            self.assertEqual(res['verdict'], 'FAIL', r)

    def test_outward_recipient_without_html_warns_when_not_strict(self):
        res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient='pat_example')
        self.assertTrue(any(c == 'format_unchecked' for c, _ in res['warnings']))

    def test_cli_outward_draft_with_recipient_and_plain_body_is_refused(self):
        # 28 Nov 2026, the email to a client: --strict --recipient <name> with no --html passed. It must exit 2 now.
        import subprocess
        for r in ('pat_example', 'gail'):
            run = subprocess.run([sys.executable, str(Path(v.__file__)), '--stdin', '--strict', '--recipient', r],
                                 input="Pat,\nThe invoice is attached.\nJon", capture_output=True, text=True)
            self.assertEqual(run.returncode, 2, (r, run.stdout))
            self.assertIn('--html', run.stdout)
            self.assertIn('Verdict: FAIL', run.stdout)

    def test_post_flag_is_the_only_way_to_skip_the_format_check_for_a_non_email(self):
        # gated_post.sh posts Markdown to GitHub: no HTML body exists. --post says so, explicitly; --recipient never does.
        res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient='william', strict=True, post=True)
        self.assertFalse([c for c, _ in res['house'] if c == 'format_unchecked'])
        self.assertEqual(res['verdict'], 'PASS')
        res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient='william', strict=True)
        self.assertEqual(res['verdict'], 'FAIL')

    def test_cli_post_flag_skips_only_the_missing_html_refusal(self):
        import subprocess
        run = subprocess.run([sys.executable, str(Path(v.__file__)), '--stdin', '--strict', '--post', '--recipient', 'william'],
                             input="Pat,\nBody.\nJon", capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        # the voice rules still apply under --post
        run = subprocess.run([sys.executable, str(Path(v.__file__)), '--stdin', '--strict', '--post', '--recipient', 'william'],
                             input="Furthermore, it is worth noting that we leverage a robust solution.\nJon", capture_output=True, text=True)
        self.assertEqual(run.returncode, 2, run.stdout)

    def test_team_and_chat_need_no_html(self):
        res = v.detect_llm_signals("Pat,\nBody.\nJon", recipient='team', strict=True)
        self.assertFalse([c for c, _ in res['house'] if c == 'format_unchecked'])
        res = v.detect_llm_signals("the note is ready.", recipient='gail', strict=True, chat=True)
        self.assertFalse([c for c, _ in res['house'] if c == 'format_unchecked'])


class RecordClaimsAndFlatAnswers(unittest.TestCase):
    def check(self, text, html=None, strict=False):
        return v.detect_llm_signals(text, recipient='reader', strict=strict, html=html)

    def test_record_claim_without_link_warns_and_strict_fails(self):
        body = '<blockquote class="gmail_quote"><p>Who decided?</p></blockquote><p>I recorded it.</p>'
        text = 'I recorded it.'
        warning = self.check(text, html=body)
        self.assertTrue(any(c == 'record_claim' and 'link' in m for c, m in warning['warnings']))
        strict = self.check(text, html=body, strict=True)
        self.assertEqual(strict['verdict'], 'FAIL')
        self.assertTrue(any(c == 'record_claim' for c, _ in strict['house']))

    def test_record_claim_passes_with_link_in_same_paragraph(self):
        body = ('<blockquote><p>Who decided?</p></blockquote>'
                '<p>I recorded it in <a href="https://example.test/notes">the notes</a>.</p>')
        res = self.check('I recorded it in the notes.', html=body, strict=True)
        self.assertFalse(any(c == 'record_claim' for c, _ in res['house']))

    def test_record_claim_needs_link_in_same_paragraph_or_list_item(self):
        separate_paragraphs = ('<p>I logged it.</p>'
                               '<p><a href="https://example.test/notes">The notes</a></p>')
        res = self.check('I logged it.', html=separate_paragraphs, strict=True)
        self.assertTrue(any(c == 'record_claim' for c, _ in res['house']))

        same_list_item = ('<ul><li><p>I logged it.</p>'
                          '<p><a href="https://example.test/notes">The notes</a></p></li></ul>')
        res = self.check('I logged it.', html=same_list_item, strict=True)
        self.assertFalse(any(c == 'record_claim' for c, _ in res['house']))

        same_paragraph = ('<p>I logged it.<br/>'
                          '<a href="https://example.test/notes">The notes</a></p>')
        res = self.check('I logged it.', html=same_paragraph, strict=True)
        self.assertFalse(any(c == 'record_claim' for c, _ in res['house']))

    def test_plain_text_record_claims_warn_with_url_instruction(self):
        for sentence in ("I've recorded it.", "I noted it.", "I wrote it up.", "It's on the list.",
                         "I filed it.", "I logged it.", "I tracked it.", "I tracked in the task list.",
                         "I put the task on a list."):
            res = self.check(sentence)
            messages = [m for c, m in res['warnings'] if c == 'record_claim']
            self.assertTrue(messages and 'add the URL' in messages[0], sentence)
            strict = self.check(sentence, strict=True)
            self.assertTrue(any(c == 'record_claim' for c, _ in strict['house']), sentence)

    def test_recorded_call_and_video_are_not_record_claims(self):
        for text in ("The recorded call and recorded video are in the folder.",
                     "I recorded a video of the demo."):
            self.assertFalse(v.record_claim_messages(text), text)
            self.assertFalse(v.record_claim_messages(text, html='<p>%s</p>' % text), text)
            self.assertFalse(any(c == 'record_claim' for c, _ in self.check(text, strict=True)['house']), text)

    def test_bare_answer_after_quote_warns_and_strict_fails(self):
        for answer in ("No.", "Yes.", "Nope.", "Yep."):
            html = ('<blockquote class="gmail_quote"><p>Is the work ready?</p></blockquote>'
                    '<p>%s The next step is clear.</p>' % answer)
            warning = self.check("I checked the work.", html=html)
            self.assertTrue(any(c == 'flat_answer' for c, _ in warning['warnings']), answer)
            flat_messages = [m for c, m in warning['warnings'] if c == 'flat_answer']
            self.assertIn('It\'s prepared but not running: <what proves it>', flat_messages[0])
            self.assertNotIn('Not yet', flat_messages[0])
            strict = self.check("I checked the work.", html=html, strict=True)
            self.assertEqual(strict['verdict'], 'FAIL', answer)
            self.assertTrue(any(c == 'flat_answer' for c, _ in strict['house']), answer)

    def test_prepared_state_passes_flat_answer_and_open_work(self):
        answer = "It's prepared but not running: I checked production at 9 AM."
        html = ('<blockquote class="gmail_quote"><p>Is the work running?</p></blockquote>'
                '<p>%s</p>' % answer)
        res = self.check(answer, html=html, strict=True)
        self.assertFalse(any(c in ('flat_answer', 'open_work') for c, _ in res['matches']),
                         res['matches'])
        self.assertFalse(any(c in ('flat_answer', 'open_work') for c, _ in res['house']),
                         res['house'])

    def test_not_a_flat_answer(self):
        for answer in ("No problem.", "No, it is still being prepared.",
                       "Yes, the setup is ready.", "Not yet. It is prepared but not running."):
            html = ('<blockquote><p>Is the work ready?</p></blockquote><p>%s</p>' % answer)
            res = self.check("I checked the work.", html=html, strict=True)
            self.assertFalse(any(c == 'flat_answer' for c, _ in res['house']), answer)

    def test_flat_answer_requires_a_preceding_blockquote(self):
        res = self.check("I checked the work.", html='<p>No.</p>', strict=True)
        self.assertFalse(any(c == 'flat_answer' for c, _ in res['house']))


class ThirdPersonSelf(unittest.TestCase):
    # The real names live in a private file this repo never holds; these tests use made-up ones.
    def setUp(self):
        saved = v.SELF_NAMES
        v.SELF_NAMES = v.build_self_names(['Author'], ['Sample'])
        self.addCleanup(setattr, v, 'SELF_NAMES', saved)

    def test_name_in_prose_fails(self):
        self.assertTrue(v.third_person_self('Sample has the password.\nThanks\nSample'))

    def test_name_inside_a_url_passes(self):
        t = 'See https://github.com/TortoiseWolfe/RescueDogs/issues/495 for the fix.\nThanks, Sample'
        self.assertEqual(v.third_person_self(t), [])

    def test_name_beside_a_url_still_fails(self):
        t = 'TortoiseWolfe fixed https://github.com/TortoiseWolfe/RescueDogs/issues/1 today.\nThanks'
        self.assertTrue(v.third_person_self(t))

class UnexplainedAcronyms(unittest.TestCase):
    def names(self, t):
        return [a for a, _ in v.find_unexplained_acronyms(t)]

    def test_bare_acronym_flagged(self):
        self.assertEqual(self.names('The CSS is broken.'), ['CSS'])

    def test_explained_in_parentheses_passes(self):
        t = 'CSS (Cascading Style Sheets, the code that controls how a page looks) is broken.'
        self.assertEqual(self.names(t), [])

    def test_spelled_out_then_acronym_passes(self):
        t = 'Cascading Style Sheets (CSS) are broken. Later CSS is fixed.'
        self.assertEqual(self.names(t), [])

    def test_spelled_out_with_little_words_passes(self):
        self.assertEqual(self.names('The Department of Motor Vehicles (DMV) called.'), [])

    def test_short_for_passes(self):
        self.assertEqual(self.names('The CSS, short for Cascading Style Sheets, is broken.'), [])

    def test_issue_number_in_parentheses_is_not_an_explanation(self):
        self.assertEqual(self.names('The PR (#776) is up.'), ['PR'])

    def test_only_first_use_is_judged(self):
        t = 'The CSS is broken. CSS (Cascading Style Sheets, page looks) again.'
        self.assertEqual(self.names(t), ['CSS'])

    def test_plural_counts_as_the_acronym(self):
        self.assertEqual(self.names('Two PRs are up.'), ['PR'])

    def test_allow_list_passes(self):
        t = 'Call at 5 PM ET, OK? Bring your ID and PC. Chattanooga, TN and the US.'
        self.assertEqual(self.names(t), [])

    def test_capitals_inside_a_url_pass(self):
        t = 'See https://github.com/TortoiseWolfe/RescueDogs/pull/PR12 and http://x.com/CSS.'
        self.assertEqual(self.names(t), [])

    def test_email_address_code_and_tags_pass(self):
        t = 'Write to CEO@example.com. Run `npm CI` or <code>API</code>. [CC>MUSE] note.'
        self.assertEqual(self.names(t), [])

    def test_quoted_reply_lines_skipped(self):
        self.assertEqual(self.names('> The API is down.\nThanks.'), [])

    def test_html_text_is_read_as_prose(self):
        self.assertEqual(self.names('<p>The <b>DNS</b> moved.</p><pre>SQL ROWS</pre>'), ['DNS'])

    def test_capital_run_joined_to_a_name_is_skipped(self):
        for t in ('The account ABC-design is invited.', 'Sign in as TTW_admin.', 'Open EBU.config today.',
                  'Use my-EBU or ACE-Step 1.5.', 'The file is DATA_export.'):
            self.assertEqual(self.names(t), [], t)

    def test_hyphen_or_dot_at_a_sentence_edge_still_flags(self):
        self.assertEqual(self.names('We use CSS. It is fine.'), ['CSS'])
        self.assertEqual(self.names('We use CSS - it is fine.'), ['CSS'])

    def test_size_after_its_number_passes(self):
        self.assertEqual(self.names('The copy is 2.1 GB.'), [])
        self.assertEqual(self.names('Plenty of GB left.'), ['GB'])

    def test_shouted_plain_word_passes(self):
        self.assertEqual(self.names('This is NOT ready.'), [])

    def test_normal_mode_warns_strict_fails(self):
        t = 'The CSS is broken.\nJon'
        loose = v.detect_llm_signals(t, recipient='gail')
        self.assertTrue(any(c == 'acronym' for c, _ in loose['warnings']))
        self.assertFalse(any(c == 'acronym' for c, _ in loose['house']))
        self.assertNotEqual(loose['verdict'], 'FAIL')
        hard = v.detect_llm_signals(t, strict=True, recipient='gail')
        self.assertTrue(any(c == 'acronym' for c, _ in hard['house']))
        self.assertEqual(hard['verdict'], 'FAIL')

def team(text, **kw):
    return v.detect_llm_signals(text, recipient='team', **kw)


def has_cat(res, cat):
    return any(c == cat for c, _ in res['house'])


class BareRefs(unittest.TestCase):
    OK_LINK = "[the shop price list change (#274)](https://github.com/o/r/pull/274)"

    def test_bare_in_sentence_fails(self):
        res = team("The price moved in #274 last week.\nJon")
        self.assertTrue(has_cat(res, 'bare_ref'))
        self.assertEqual(res['verdict'], 'FAIL')

    def test_message_names_ref_and_quotes_context(self):
        msg = v.bare_ref_matches("The price moved in #274 last week.")[0]
        self.assertIn('#274', msg)
        self.assertIn('price moved in #274 last week', msg)

    def test_number_only_link_fails(self):
        for t in ("See [#274](https://github.com/o/r/pull/274).",
                  "See [PR #274](https://github.com/o/r/pull/274).",
                  "See [change #274](https://github.com/o/r/pull/274)."):
            self.assertTrue(has_cat(team(t + "\nJon"), 'bare_ref'), t)

    def test_link_with_words_passes(self):
        res = team("The price moved in " + self.OK_LINK + ".\nJon")
        self.assertFalse(has_cat(res, 'bare_ref'))
        self.assertEqual(v.bare_ref_matches("See " + self.OK_LINK), [])
        self.assertEqual(v.bare_ref_matches(
            "[the castle background ticket (#151)](https://github.com/o/r/issues/151)"), [])

    def test_forms_of_reference(self):
        for t in ("PR #12 landed.", "pull request #12 landed.", "issue #12 is open.",
                  "owner/repo#12 is open."):
            self.assertEqual(len(v.bare_ref_matches(t)), 1, t)

    def test_code_is_exempt(self):
        self.assertEqual(v.bare_ref_matches("Run `git show #274` now."), [])
        self.assertEqual(v.bare_ref_matches("Run:\n```\ngit show #274\n```\nDone."), [])

    def test_url_anchor_is_not_a_ref(self):
        self.assertEqual(v.bare_ref_matches("Open https://example.com/page#12 now."), [])

    def test_default_recipient_stays_silent(self):
        res = v.detect_llm_signals("The price moved in #274 last week.\nJon", recipient='gail')
        self.assertFalse(has_cat(res, 'bare_ref'))
        res = v.detect_llm_signals("The price moved in #274 last week.\nJon")
        self.assertFalse(has_cat(res, 'bare_ref'))

    def test_team_jargon_hard_fails_unless_glossed(self):
        self.assertTrue(has_cat(team("The repo moved.\nJon"), 'jargon'))
        self.assertFalse(has_cat(team("The repo moved, which means the code folder.\nJon"), 'jargon'))

    def test_team_has_no_word_limit(self):
        res = team(("Short plain words here. " * 100) + "\nJon")
        self.assertFalse(has_cat(res, 'length'))


class FactKeeper(unittest.TestCase):
    ORIG = ("The price lives in `src/lib/cosmetics.ts` and in apps/api/src/lib/prices.ts.\n"
            "Details: https://example.com/docs/prices. Merged by #274 on 29 Oct at 7:48 PM.\n"
            "The demo is 42s long and 2.1 GB, costs $5, and saved 30%.\n"
            "```\ngit log --oneline\n```\n- [x] done\n- [ ] todo\nJon")

    def problems(self, new):
        return v.dropped_facts(self.ORIG, new)

    def test_same_text_passes(self):
        self.assertEqual(self.problems(self.ORIG), [])

    def test_dropped_path_fails(self):
        p = self.problems(self.ORIG.replace('apps/api/src/lib/prices.ts', 'the price file'))
        self.assertTrue(any('apps/api/src/lib/prices.ts' in x for x in p), p)

    def test_dropped_url_fails(self):
        p = self.problems(self.ORIG.replace('https://example.com/docs/prices', 'the docs'))
        self.assertTrue(any('https://example.com/docs/prices' in x for x in p), p)

    def test_added_mention_fails(self):
        p = self.problems(self.ORIG + "\nThanks @someone")
        self.assertTrue(any('@someone' in x for x in p), p)

    def test_mention_already_there_passes(self):
        orig = "Thanks @someone for the help."
        self.assertEqual(v.dropped_facts(orig, "Many thanks to @someone."), [])

    def test_everything_moved_into_details_passes(self):
        new = ("Plain opening sentences.\n\n<details>\n<summary>Technical details</summary>\n\n"
               + self.ORIG.replace('Jon', '') + "\n</details>\n")
        self.assertEqual(self.problems(new), [])

    def test_bare_ref_turned_into_link_passes(self):
        orig = "It landed in #274."
        new = "It landed in [words here (#274)](https://github.com/o/r/pull/274)."
        self.assertEqual(v.dropped_facts(orig, new), [])

    def test_ref_kept_by_issue_url_only(self):
        self.assertEqual(v.dropped_facts("See #12.", "See [the ticket](https://github.com/o/r/issues/12)."), [])
        self.assertTrue(v.dropped_facts("See #12.", "See the ticket."))

    def test_dropped_ref_number_unit_date_code_fail(self):
        for old, new in (("See #12.", "See it."), ("It took 42s.", "It took a while."),
                         ("Seen 29 Oct.", "Seen then."), ("Seen at 7:48 PM.", "Seen late."),
                         ("Run `make test`.", "Run the tests."),
                         ("It cost $5.", "It cost little.")):
            self.assertTrue(v.dropped_facts(old, new), old)

    def test_case_ignored_except_code(self):
        self.assertEqual(v.dropped_facts("It is 2.1 GB, 29 Oct.", "it is 2.1 gb, 29 OCT."), [])
        self.assertTrue(v.dropped_facts("Run `Make Test`.", "Run `make test`."))

    def test_unequal_checkbox_counts_fail(self):
        p = self.problems(self.ORIG.replace('- [ ] todo', '- [x] todo'))
        self.assertTrue(any('checkbox' in x for x in p), p)

    def test_main_prints_facts_dropped_and_fails(self):
        import subprocess, tempfile
        here = Path(__file__).parent / 'email_voice_check.py'
        with tempfile.TemporaryDirectory() as d:
            orig = Path(d) / 'orig.md'
            orig.write_text("See https://example.com/a for it.\nJon")
            html = Path(d) / 'body.html'
            html.write_text(HOUSE_CARD_BODY)
            run = lambda body: subprocess.run(
                [sys.executable, str(here), '--stdin', '--strict', '--recipient', 'gail', '--html', str(html),
                 '--keep-facts-from', str(orig)], input=body, capture_output=True, text=True)
            ok = run("See https://example.com/a for it.\nJon")
            self.assertEqual(ok.returncode, 0, ok.stdout)
            bad = run("See the page for it.\nJon")
            self.assertEqual(bad.returncode, 2)
            self.assertIn('FACTS DROPPED:', bad.stdout)
            self.assertIn('https://example.com/a', bad.stdout)
            self.assertIn('Verdict: FAIL', bad.stdout)


class TeamRelaxedRules(unittest.TestCase):
    """29 Oct pilot: strict email-only rules misfire on ticket text."""
    def all_cats(self, res):
        return [c for c, _ in res['matches']] + [c for c, _ in res['house']]

    def check(self, text, recipient='team'):
        return v.detect_llm_signals(text, strict=True, recipient=recipient)

    def test_reflection_question_is_fine_for_team(self):
        t = "What did you learn in completing this ticket?\nThe price list is in one place now.\n"
        self.assertNotIn('question_to_reader', self.all_cats(self.check(t)))
        self.assertIn('question_to_reader', self.all_cats(self.check(t, 'jonathan')))

    def test_plans_are_fine_for_team(self):
        t = "I'll add the tests next. This is still open and not yet done; we plan to ship soon.\n"
        cats = self.all_cats(self.check(t))
        self.assertNotIn('promises_future_work', cats)
        self.assertNotIn('open_work', cats)
        self.assertIn('open_work', self.all_cats(self.check(t, 'jonathan')))

    def test_sender_we_is_fine_for_team(self):
        t = "We moved the shop onto one price list and our tests pass.\n"
        self.assertNotIn('sender_we', self.all_cats(self.check(t)))
        self.assertIn('sender_we', self.all_cats(self.check(t, 'jonathan')))

    def test_other_team_checks_still_run(self):
        res = self.check("The change is in #274 today.\n")
        self.assertIn('bare_ref', self.all_cats(res))
        self.assertIn('jargon', self.all_cats(self.check("The repo moved.\n")))

    def test_closing_lines_may_stay_bare(self):
        for line in ("Closes #274", "fixes #274", "RESOLVES #274", "- Closes #274", "Closes o/r#274",
                     "Closes #1, closes #2"):
            self.assertFalse(v.bare_ref_matches(line + "\n"), line)

    def test_closing_exemption_is_only_for_line_starts(self):
        self.assertTrue(v.bare_ref_matches("This also closes #274 for us.\n"))
        self.assertTrue(v.bare_ref_matches("Closes #274\nSee #275 for more.\n"))


class TeamQuotes(unittest.TestCase):
    def test_quoted_praise_word_passes(self):
        t = "I fixed the backup job.\n> It must be robust.\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'PASS')
        self.assertIn('note: 1 quoted line not judged', res['skipped_note'])

    def test_unquoted_praise_word_fails(self):
        t = "The backup is robust.\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertTrue(any(c == 'generic_praise' for c, _ in res['matches']))

    def test_fenced_dashes_pass(self):
        t = "Here is the prompt:\n```\n- dashes - like - this -\n```\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'PASS')
        self.assertIn('note: 1 code block not judged', res['skipped_note'])

    def test_four_backtick_fence_holds_inner_fences(self):
        t = ("See the prompt below.\n````\nContext: issue #12\nFIND:\n```\n"
             "  answers: x;\n```\n// fixes it (#12)\n```\ny: z\n```\n````\nJon")
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'PASS')
        self.assertIn('note: 1 code block not judged', res['skipped_note'])

    def test_four_backtick_fence_hides_acronyms(self):
        t = ("See the prompt below.\n````\nFIND:\n```\nx\n```\n"
             "// own rows only under RLS\n````\nJon")
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'PASS')

    def test_inline_dash_passes(self):
        t = "Run `git log - oneline` now.\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'PASS')

    def test_ordinary_dashes_fail(self):
        t = "The site is down - and I am sad - because of dashes - today.\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertTrue(any('mid-sentence dashes' in m for c, m in res['matches']))

    def test_quoted_bare_ref_passes(self):
        t = "I checked the notes.\n> see #77 for the old notes\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'PASS')

    def test_unquoted_bare_ref_fails(self):
        t = "See #77 for the notes.\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertTrue(any(c == 'bare_ref' for c, _ in res['house']))

    def test_mostly_quoted_fails(self):
        t = "Notes:\n> 1\n> 2\n> 3\nJon"
        res = v.detect_llm_signals(t, recipient='team', strict=True)
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertTrue(any(c == 'mostly_quoted' for c, _ in res['house']))

    def test_skipped_note_only_when_skipped(self):
        res = v.detect_llm_signals("Plain words.\nJon", recipient='team', strict=True)
        self.assertIsNone(res['skipped_note'])

    def test_fact_keeper_sees_inside_quote(self):
        orig = "See > https://example.com/a"
        new = "See > the page"
        problems = v.dropped_facts(orig, new)
        self.assertTrue(any('https://example.com/a' in p for p in problems))

    def test_default_and_greg_still_judge_quotes(self):
        t = "I fixed it.\n> It is robust.\nJon"
        # Default (greg)
        res_greg = v.detect_llm_signals(t, strict=True) # default recipient is greg
        self.assertEqual(res_greg['verdict'], 'FAIL')
        self.assertTrue(any(c == 'generic_praise' for c, _ in res_greg['matches']))
        
        # Explicit greg
        res_greg_explicit = v.detect_llm_signals(t, strict=True, recipient='greg')
        self.assertEqual(res_greg_explicit['verdict'], 'FAIL')
        
        # No recipient
        res_none = v.detect_llm_signals(t, strict=True, recipient=None)
        self.assertEqual(res_none['verdict'], 'FAIL')


class AccessAsk(unittest.TestCase):
    GAIL = ("Could you add owner@example.com as a Viewer in your Google Analytics so I can "
            "read the traffic numbers?\nJon")
    PROOF = "docs/access-inventory.md has no Analytics row; headless load of analytics.google.com shows no property"

    def run_cli(self, body, *extra):
        import subprocess
        return subprocess.run([sys.executable, str(Path(v.__file__)), '--stdin', *extra],
                              input=body, capture_output=True, text=True)

    def test_gail_sentence_fails_strict(self):
        res = v.detect_llm_signals(self.GAIL, strict=True, recipient='gail')
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertTrue(any(c == 'access_ask' for c, _ in res['house']))

    def test_failure_names_the_sentence(self):
        out = self.run_cli(self.GAIL, '--strict', '--recipient', 'gail')
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('[access_ask]', out.stdout)
        self.assertIn('add owner@example.com as a Viewer', out.stdout)

    def test_proof_passes(self):
        res = v.detect_llm_signals(self.GAIL, strict=True, recipient='gail', access_proof=self.PROOF)
        self.assertFalse(any(c == 'access_ask' for c, _ in res['house']))
        self.assertIn(self.PROOF, res['access_note'])

    def test_cli_proof_flag_passes_the_gate(self):
        out = self.run_cli(self.GAIL, '--strict', '--recipient', 'gail', '--access-proof', self.PROOF)
        self.assertNotIn('[access_ask]', out.stdout)
        self.assertIn('allowed on proof', out.stdout)

    def test_cli_proof_flag_needs_a_value(self):
        out = self.run_cli(self.GAIL, '--strict', '--access-proof')
        self.assertEqual(out.returncode, 2)

    def test_one_word_proof_is_not_proof(self):
        res = v.detect_llm_signals(self.GAIL, strict=True, recipient='gail', access_proof='checked')
        self.assertTrue(any(c == 'access_ask' for c, _ in res['house']))

    def test_not_strict_only_warns(self):
        res = v.detect_llm_signals(self.GAIL, strict=False, recipient='gail')
        self.assertFalse(any(c == 'access_ask' for c, _ in res['house']))
        self.assertTrue(any(c == 'access_ask' for c, _ in res['warnings']))

    def test_other_asks_flag(self):
        for sentence in ("Please invite me to the workspace.",
                         "Can you give me access to the dashboard?",
                         "Grant access to the Search Console property.",
                         "Please share access with me.",
                         "Send me the password for the shop.",
                         "I need admin access to fix it.",
                         "Add me to the Slack channel.",
                         "I need a sign-in for the vendor portal.",
                         "Could you make Jon an Editor? Add him as an editor."):
            self.assertTrue(v.access_ask_hits(sentence + "\nJon"), sentence)

    def test_ordinary_sentences_do_not_flag(self):
        for sentence in ("You can view the report in the dashboard.",
                         "Sign in at app.harmonicegg.com/pricing to see the new prices.",
                         "The PDF viewer shows the invoice.",
                         "I added the new page to the menu.",
                         "I shared the report with Greg.",
                         "Your admin page lists every order.",
                         "Log in to see your orders.",
                         "I have access to the analytics already."):
            self.assertEqual(v.access_ask_hits(sentence + "\nJon"), [], sentence)

    def test_quoted_and_code_are_skipped(self):
        t = '> Could you add me as a Viewer?\nThanks for the note.\nJon'
        self.assertEqual(v.access_ask_hits(t), [])
        t = 'You wrote "invite me" in the form and I read it.\nJon'
        self.assertEqual(v.access_ask_hits(t), [])

    def test_team_text_exempt(self):
        res = v.detect_llm_signals("Please add me to the repo as a collaborator.", strict=True, recipient='team')
        self.assertFalse(any(c == 'access_ask' for c, _ in res['house'] + res['warnings']))


class UnlinkedRefs(unittest.TestCase):
    """A reference to one item (card, issue, pull request, message, commit) is a link (2 Nov 2026)."""
    SHAPE = "They are cards 110 in the Ops Deck and 97 in the Support Deck, respectively, and that's where it lives."

    def check(self, text, html=None, strict=False, recipient='reader'):
        return v.detect_llm_signals(text, recipient=recipient, strict=strict, html=html)

    def refs(self, res):
        return [m for c, m in res['house'] + res['warnings'] if c == 'unlinked_ref']

    def test_each_kind_warns_then_fails_strict(self):
        for s in ("See card 110.", "See Deck card 12.", "See card #12.", "See issue 45.", "See issue #45.",
                  "See ticket 7.", "See PR 12.", "See pull request 12.", "See #123.", "See owner/repo#12.",
                  "See message 1535.", "See Talk message 1535.", "See commit abc1234.",
                  "See commit 0123456789abcdef0123456789abcdef01234567."):
            res = self.check(s)
            self.assertTrue(any(c == 'unlinked_ref' for c, _ in res['warnings']), s)
            self.assertFalse(any(c == 'unlinked_ref' for c, _ in res['house']), s)
            self.assertEqual(self.check(s, strict=True)['verdict'], 'FAIL', s)
            self.assertTrue(any(c == 'unlinked_ref' for c, _ in self.check(s, strict=True)['house']), s)

    def test_cards_list_flags_both_numbers(self):
        msgs = self.refs(self.check(self.SHAPE, strict=True))
        self.assertEqual(len(msgs), 2)
        self.assertIn('cards 110', msgs[0])
        self.assertIn('97', msgs[1])
        self.assertIn('card 110)](url)', msgs[0])        # the suggestion names the fix

    def test_html_both_linked_passes(self):
        html = ('<p>They are cards <b><a href="https://example.test/c/110">110</a></b> in the Ops Deck and '
                '<b><a href="https://example.test/c/97">97</a></b> in the Support Deck.</p>')
        res = self.check("They are cards 110 in the Ops Deck and 97 in the Support Deck.", html=html, strict=True)
        self.assertEqual(self.refs(res), [])

    def test_html_one_linked_one_not_flags_the_other(self):
        html = ('<p>They are cards <b><a href="https://example.test/c/110">110</a></b> in the Ops Deck and '
                '97 in the Support Deck.</p>')
        msgs = self.refs(self.check("x", html=html))
        self.assertEqual(len(msgs), 1)
        self.assertIn('97', msgs[0])

    def test_html_whole_phrase_linked_passes(self):
        html = '<p>See <b><a href="https://example.test/i/45">the hosting ticket (issue 45)</a></b>.</p>'
        self.assertEqual(self.refs(self.check("x", html=html)), [])

    def test_html_unlinked_is_a_hard_fail_without_strict(self):
        res = self.check("x", html='<p>See issue 45.</p>')
        self.assertTrue(any(c == 'unlinked_ref' for c, _ in res['house']))
        self.assertEqual(res['verdict'], 'FAIL')

    def test_plain_text_url_in_parentheses_passes(self):
        s = "They are cards 110 (https://example.test/c/110) and 97 (https://example.test/c/97) on the boards."
        self.assertEqual(self.refs(self.check(s, strict=True)), [])
        s2 = "Cards 110 and 97 are here (https://example.test/c/110, https://example.test/c/97)."
        self.assertEqual(self.refs(self.check(s2, strict=True)), [])

    def test_plain_text_url_in_other_sentence_does_not_count(self):
        s = "See card 110. The board is at https://example.test/board."
        self.assertEqual(len(self.refs(self.check(s))), 1)

    def test_markdown_link_counts_as_linked(self):
        s = "Read [the hosting card (card 110)](https://example.test/c/110) first."
        self.assertEqual(self.refs(self.check(s, strict=True)), [])

    def test_quantities_and_numbers_pass(self):
        for s in ("I closed 3 cards today.", "There are 16 topics.", "We found 501 testimonials.",
                  "Two issues remain.", "See page 2 of the PDF.", "It costs $12.", "The version is 2.0.11.",
                  "We run v1.5.2 now.", "The call is at 9:00 AM on 2 Nov 2026.", "Phone 555-0100.",
                  "I fixed issue 3 times over.", "Send the message 5 minutes before.", "Card 2 of 5 is done."):
            self.assertEqual(self.refs(self.check(s, strict=True)), [], s)

    def test_quoted_reply_text_is_not_judged(self):
        self.assertEqual(self.refs(self.check("> Is issue 45 done?\nYes, it is done.", strict=True)), [])
        html = ('<p>Yes, it is done.</p><blockquote class="gmail_quote">Is issue 45 done? '
                'See cards 110 and 97.</blockquote>')
        self.assertEqual(self.refs(self.check("x", html=html)), [])

    def test_code_is_not_judged(self):
        self.assertEqual(self.refs(self.check("Run `git show commit abc1234` now.", strict=True)), [])
        self.assertEqual(self.refs(self.check("x", html='<p>Run <code>issue 45</code> now.</p>')), [])

    def test_team_hash_form_stays_with_bare_ref(self):
        res = self.check("See #123.", strict=True, recipient='team')
        self.assertTrue(any(c == 'bare_ref' for c, _ in res['house']))
        self.assertEqual(self.refs(res), [])
        res = self.check("See card 110.", strict=True, recipient='team')
        self.assertEqual(len(self.refs(res)), 1)

    def test_chat_profile_is_not_judged(self):
        res = v.detect_llm_signals("saw message 1535, all good", strict=True, chat=True)
        self.assertEqual(self.refs(res), [])


class ChatVoice(unittest.TestCase):
    PASSING_CHAT = (
        "hey, did the link open? i found it in the notes, the page looked fine on my end.",
        "yeah, that makes sense, the old page was gone when i checked, so i left the live one alone.",
        "sorry, just seeing this.. maybe the timing was off, did you mean the other page?",
        "i saw that too, the first version felt a little long, but the last line gets the point across.",
        "thanks, that helps, i had the same question when i read it, the second option seems clearer.",
    )

    def check(self, text, **kwargs):
        return v.detect_llm_signals(text, strict=True, chat=True, **kwargs)

    def house_categories(self, result):
        return [category for category, _ in result['house']]

    def test_plain_chat_examples_pass(self):
        for text in self.PASSING_CHAT:
            words = len(text.split())
            self.assertGreaterEqual(words, 10, text)
            self.assertLessEqual(words, 25, text)
            self.assertEqual(self.check(text)['verdict'], 'PASS', text)

    def test_chat_length_over_60_fails(self):
        result = self.check("plain words stay here " * 16)
        self.assertIn('chat_length', self.house_categories(result))
        self.assertEqual(result['verdict'], 'FAIL')

    def test_data_dump_threshold_and_urls(self):
        result = self.check("the note had version 8.4.27 and status_name in it.")
        self.assertIn('data_dump', self.house_categories(result))
        self.assertEqual(v.chat_data_dump_matches(
            "the page is here https://example.test/a#123 and tag 1.2.3"), [])
        self.assertEqual(v.chat_data_dump_matches(
            "Tuesday 27 October at 10:04 PM"), [])
        dated = v.chat_data_dump_matches(
            "Tuesday 27 October at 10:04 PM, the page was ready with status_name.")
        self.assertIn('weekday/month date with time', dated[0][1])
        self.assertNotIn('clock time', dated[0][1])

    def test_ip_or_hash_fails_alone(self):
        for text in ("the host replied from 192.0.2.1",
                     "the build id was 1a2b3c4d"):
            result = self.check(text)
            self.assertIn('data_dump', self.house_categories(result), text)
            self.assertEqual(result['verdict'], 'FAIL', text)

    def test_machine_detail_patterns(self):
        samples = (
            ("the release was 8.4.27, the note was short", "version"),
            ("i saw status_name in the note, it looked odd", "identifier"),
            ("nginx:latest was in the note, nothing else changed", "image or container name"),
            ("sample-web-1 was in the note, nothing else changed", "container name"),
            ("the note mentioned sample-project#123, nothing else changed", "ticket reference"),
            ("the call was at 9:15 PM, then i left", "clock time"),
        )
        for text, detail in samples:
            with self.subTest(detail=detail):
                result = self.check(text + " and value 8.4.27")
                self.assertIn('data_dump', self.house_categories(result), text)

    def test_gloss_markers_and_parenthetical_definitions_fail(self):
        for text in ("the container, meaning one running copy, is down.",
                     "the page, i.e. the separate copy, is ready.",
                     "the page is ready (one running copy of the app)."):
            result = self.check(text)
            self.assertIn('gloss', self.house_categories(result), text)

    def test_each_chat_structure_rule_fails(self):
        for text in ("# Update\nit is ready.",
                     "Name | state\n--- | ---\nsite | ready",
                     "**it is ready**",
                     "**x**",
                     "__y__",
                     "- it is ready",
                     "it is ready — all good",
                     "Status: it is ready",
                     "2 Oct: the page was up"):
            with self.subTest(text=text):
                result = self.check(text)
                self.assertIn('chat_structure', self.house_categories(result), text)

    def test_short_numbered_choices_are_allowed(self):
        text = "1. keep this one\n2. use the other one"
        self.assertEqual(self.check(text)['verdict'], 'PASS')

    def test_more_than_three_numbered_choices_fail(self):
        text = "1. keep this\n2. use that\n3. wait a bit\n4. try again"
        self.assertIn('chat_structure', self.house_categories(self.check(text)))

    def test_email_specific_rules_are_disabled_for_chat(self):
        cases = (
            ("the container is down.", {}),
            ("the API is fine.", {}),
            ("yes, that sounds good.", {"is_reply": True}),
            ("the note is ready.", {"html": "<p>Heading</p><p>- one</p><p>- two</p>"}),
            (("plain words stay here " * 18), {}),
            ("what do you think?", {}),
        )
        for text, options in cases:
            with self.subTest(text=text[:35]):
                result = self.check(text, **options)
                self.assertNotIn('jargon', self.house_categories(result))
                self.assertNotIn('acronym', self.house_categories(result))
                self.assertNotIn('no_quoting', self.house_categories(result))
                self.assertNotIn('format_unchecked', self.house_categories(result))
                self.assertNotIn('format_bullets', self.house_categories(result))
                self.assertNotIn('format_markdown', self.house_categories(result))
                self.assertNotIn('length', self.house_categories(result))
        self.assertIn('chat_length', self.house_categories(self.check("plain words stay here " * 18)))

    def test_sender_we_is_warning_only(self):
        result = self.check("we left it there, it looks fine.")
        self.assertEqual(result['verdict'], 'PASS')
        self.assertTrue(any(c == 'sender_we' for c, _ in result['warnings']))
        self.assertNotIn('sender_we', self.house_categories(result))

    def test_promises_and_open_work_remain_strict(self):
        for recipient in ('greg', 'team'):
            for text, category in (("I'll check that after lunch.", "promises_future_work"),
                                   ("it is still open.", "open_work")):
                result = self.check(text, recipient=recipient)
                self.assertIn(category, [c for c, _ in result['matches']], text)
                self.assertEqual(result['verdict'], 'FAIL', text)

    def test_label_colon_and_narration_are_signals_in_every_profile(self):
        for chat in (False, True):
            with self.subTest(chat=chat):
                label = v.detect_llm_signals(
                    "What the logs prove: the page is up.", chat=chat, strict=True, recipient='reader')
                self.assertTrue(any(c == 'label_colon_opener' for c, _ in label['matches']))
                self.assertEqual(label['verdict'], 'FAIL')
                narration = v.detect_llm_signals(
                    "Short version, the page is up.", chat=chat, strict=True, recipient='reader')
                self.assertTrue(any(c == 'narration' for c, _ in narration['matches']))
                self.assertEqual(narration['verdict'], 'FAIL')

    def test_all_narration_phrases_are_signals(self):
        examples = (
            "one thing you should know is the page is up.",
            "before anything else, the page is up.",
            "I ruled out the other page, this one is up.",
            "what matters is the page is up.",
            "honest caveats, the page is up.",
            "short answer, the page is up.",
            "short version, the page is up.",
        )
        for text in examples:
            with self.subTest(text=text):
                result = v.detect_llm_signals(text, recipient='reader')
                self.assertTrue(any(c == 'narration' for c, _ in result['matches']))

    def test_chat_specific_failures_are_advisory_without_strict(self):
        result = v.detect_llm_signals("it is ready — no extra detail.", chat=True)
        self.assertFalse(any(c == 'chat_structure' for c, _ in result['house']))
        self.assertTrue(any(c == 'chat_structure' for c, _ in result['warnings']))


# 6 Dec 2026: Jonathan, on a reply draft to Greg that had passed the check: "it's obviously by email,
# that's where he's reading it at, he know's we're both in eastern time zone, it should fail the
# voice check for being to proper".
JONS_OPENING = "Three things to settle by email, so Monday's 10:00 AM Eastern call can go to building."


# 13 Dec 2026: Jonathan, on a draft to William that said "staging first and production in a window":
# "not something I'd ever say, what does that even mean ... what fucking window?"
class HubWords(unittest.TestCase):
    def hub(self, text, recipient='william', strict=True, **kw):
        res = v.detect_llm_signals(text + "\nJon", strict=strict, recipient=recipient, **kw)
        return res, [m for c, m in res['house'] if c == 'hub_word']

    def test_in_a_window_fails_with_the_plain_word_hint(self):
        res, found = self.hub("We try it on staging first, then production in a window.")
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertEqual(len(found), 1, found)
        self.assertIn('in a window', found[0])
        self.assertIn('say the day, e.g. "Monday night", or cut it', found[0])

    def test_production_window_fails(self):
        self.assertTrue(self.hub("The production window is not set yet.")[1])
        self.assertTrue(self.hub("We need a maintenance window for it.")[1])

    def test_the_window_fails_next_to_release_words(self):
        self.assertTrue(self.hub("It goes live in the window we agreed.")[1])
        self.assertTrue(self.hub("We deploy to production once the window opens.")[1])

    def test_a_literal_window_is_fine(self):
        for t in ("The sign sits in a window on Market Street.", "Please close the window before you leave.",
                  "She waved from the window of the shop."):
            self.assertEqual(self.hub(t)[1], [], t)

    def test_lane_fails_but_roads_and_pools_pass(self):
        self.assertTrue(self.hub("A lane is checking the backups tonight.")[1])
        self.assertTrue(self.hub("I started a new lane for the migration.")[1])
        for t in ("The bike lane on Broad Street is closed.", "We swim in the third lane.", "The lane closure ends Friday."):
            self.assertEqual(self.hub(t)[1], [], t)

    def test_the_hub_fails_but_a_community_hub_passes(self):
        self.assertTrue(self.hub("I will ask the hub to look at it.")[1])
        for t in ("The community hub opens at nine.", "Chattanooga is the hub of the region.", "The USB hub is on the desk."):
            self.assertEqual(self.hub(t)[1], [], t)

    def test_drain_fails_for_queues_but_pipes_and_batteries_pass(self):
        self.assertTrue(self.hub("I will drain the queue on Monday.")[1])
        self.assertTrue(self.hub("We drain the blocked rows first.")[1])
        for t in ("The storm drain was clogged.", "The update does not drain the battery."):
            self.assertEqual(self.hub(t)[1], [], t)

    def test_a_warning_without_strict_and_exempt_for_team_chat_and_posts(self):
        text = "Then production in a window."
        res, found = self.hub(text, strict=False)
        self.assertEqual(found, [])
        self.assertTrue(any(c == 'hub_word' for c, _ in res['warnings']))
        self.assertEqual(self.hub(text, recipient='team')[1], [])
        self.assertEqual(self.hub(text, chat=True)[1], [])
        self.assertEqual(self.hub(text, post=True)[1], [])

    def test_quoted_words_are_left_alone(self):
        self.assertEqual(self.hub('He said "production in a window" and we asked what it meant.')[1], [])


# 13 Dec 2026: a draft to William stacked three reasons; tone and recited process stay with the senior reviewer.
class BecauseChain(unittest.TestCase):
    SENTENCE = ("Bookmarks because the app needs a saved list, Registration because new members must sign up, "
                "and user_oidc because sign-in goes through it.")

    def chain(self, text, recipient='william', strict=True, **kw):
        res = v.detect_llm_signals(text + "\nJon", strict=strict, recipient=recipient, **kw)
        return res, [m for c, m in res['house'] if c == 'because_chain'], [m for c, m in res['warnings'] if c == 'because_chain']

    def test_three_reasons_in_one_sentence_fail_for_william(self):
        res, found, _ = self.chain(self.SENTENCE)
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertEqual(len(found), 1, found)
        self.assertIn('3 "because"', found[0])

    def test_three_reasons_across_one_run_of_sentences_fail(self):
        text = "Bookmarks because we need a list. Registration because members sign up. user_oidc because sign-in uses it."
        self.assertEqual(len(self.chain(text)[1]), 1)

    def test_two_reasons_pass(self):
        self.assertEqual(self.chain("Bookmarks because we need a list, and Registration because members sign up.")[1], [])

    def test_reasons_split_by_a_blank_line_are_not_one_run(self):
        text = "Bookmarks because we need a list.\n\nRegistration because members sign up.\n\nuser_oidc because sign-in uses it."
        self.assertEqual(self.chain(text)[1], [])

    def test_not_flagged_for_other_recipients(self):
        for r in ('greg', 'team'):
            self.assertEqual(self.chain(self.SENTENCE, recipient=r)[1], [], r)

    def test_without_strict_it_warns_instead_of_failing(self):
        _, found, warned = self.chain(self.SENTENCE, strict=False)
        self.assertEqual(found, [])
        self.assertEqual(len(warned), 1)


class TooProper(unittest.TestCase):
    def proper(self, text, recipient='greg', strict=True, **kw):
        res = v.detect_llm_signals(text, strict=strict, recipient=recipient, **kw)
        return res, [m for c, m in res['house'] if c == 'too_proper']

    def test_the_opening_that_got_through_now_fails_every_rule(self):
        res, found = self.proper(JONS_OPENING + "\nJon")
        self.assertEqual(res['verdict'], 'FAIL')
        joined = '\n'.join(found)
        for words in ('by email', '10:00 AM Eastern', '10:00', 'Three things to', 'so Monday'):
            self.assertIn(words, joined)
        self.assertEqual(len(found), 5, found)

    def test_fails_without_strict_too(self):
        res, found = self.proper(JONS_OPENING + "\nJon", strict=False)
        self.assertEqual(res['verdict'], 'FAIL')
        self.assertTrue(found)

    def test_every_recipient_except_team(self):
        for r in ('greg', 'william', 'gail', 'someone-new'):
            with self.subTest(r=r):
                self.assertTrue(self.proper("Settle it by email later.\nJon", recipient=r)[1])
        self.assertEqual(self.proper("Settle it by email later.\nJon", recipient='team')[1], [])

    def test_chat_and_posts_are_exempt(self):
        text = "Call at 10:00 AM Eastern, by email.\nJon"
        self.assertEqual(self.proper(text, chat=True)[1], [])
        self.assertEqual(self.proper(text, post=True)[1], [])

    def test_rule_1_names_the_medium(self):
        for s in ("Settle it by email.", "Reply over email.", "Let's discuss it via email.", "Confirm it through email.",
                  "In this email I cover the plan.", "This email is to confirm Monday.",
                  "This email will cover the plan.", "The purpose of this email is Monday.",
                  "I'm writing to confirm Monday.", "I am writing to confirm Monday.",
                  "I am writing you about Monday."):
            with self.subTest(s=s):
                found = self.proper(s + "\nJon")[1]
                self.assertTrue(any('medium inside the medium' in m for m in found), (s, found))

    def test_rule_1_other_meanings_of_email_and_writing_pass(self):
        for s in ("Search the list by email.", "The contact form sends each booking to you by email.",
                  "The form was just writing to the old sheet.", "I'm writing in Python.",
                  "I'm writing to the old sheet."):
            with self.subTest(s=s):
                found = [m for m in self.proper(s + "\nJon")[1] if 'medium inside the medium' in m]
                self.assertEqual(found, [], s)

    def test_rule_2_time_zone_next_to_a_clock_time(self):
        for s in ("The call is at 10 AM Eastern.", "The call is at 10 AM ET.", "The call is at 10 am EST.",
                  "The call is at 10:30 AM EDT.", "The call is at 2 p.m. Eastern.", "Call at 14:30 ET.",
                  "The call is at 10 AM Eastern Time.", "The call is at 10 AM (ET)."):
            with self.subTest(s=s):
                found = self.proper(s + "\nJon")[1]
                self.assertTrue(any('time zone next to a clock time' in m for m in found), (s, found))

    def test_rule_2_reader_elsewhere_turns_the_zone_off(self):
        text = "The call is at 10 AM Eastern.\nJon"
        self.assertEqual(self.proper(text, reader_elsewhere=True)[1], [])
        self.assertTrue(self.proper(text)[1])

    def test_rule_2_plain_zone_to_a_reader_elsewhere_passes(self):
        text = "The call is at 10 AM Pacific, which is 1 PM for me.\nJon"
        self.assertEqual(self.proper(text, reader_elsewhere=True)[1], [])
        text2 = "The call is at 7 AM Pacific.\nJon"
        self.assertEqual(self.proper(text2, reader_elsewhere=True)[1], [])

    def test_rule_2_words_that_only_look_like_a_zone_pass(self):
        for s in ("We tried 5 est cases.", "That is 3 et al in the paper.", "It took 10 minutes.",
                  "The Eastern site is up.", "Chapter 3 ETA is Friday.",
                  "Our office is at 12 Eastern Ave.", "We have 3 Eastern Shore clients."):
            with self.subTest(s=s):
                self.assertEqual(self.proper(s + "\nJon")[1], [], s)

    def test_rule_3_round_hour_with_colon_zero_zero(self):
        for s in ("The call is at 10:00 AM.", "The call is at 10:00.", "The call is at 2:00 pm.",
                  "The call is at 14:00."):
            with self.subTest(s=s):
                found = self.proper(s + "\nJon")[1]
                self.assertTrue(any('":00"' in m for m in found), (s, found))

    def test_rule_3_half_hours_and_other_numbers_pass(self):
        for s in ("The call is at 10:30 AM.", "The call is at 9:15.", "Version 1.10:00 is not a thing.",
                  "The log line says 10:00:05.", "See https://example.com/a:10:00 for it.",
                  "The call is at 10 AM.", "The call is at 10."):
            with self.subTest(s=s):
                found = [m for m in self.proper(s + "\nJon")[1] if '":00"' in m]
                self.assertEqual(found, [], s)

    def test_rule_4_set_up_sentences(self):
        for s in ("Three things to settle.", "A few things to cover.", "A couple of things to go over today.",
                  "Two quick items I need from you:", "Four questions I need answered:",
                  "Here are the questions.", "Here are three updates.", "Below are the questions.",
                  "Following are the items.",
                  "I'll keep it short so the call can go to building.",
                  "Answer these so Monday's meeting can focus on the plan.",
                  "I wanted to reach out about the site.", "I wanted to let you know the page is up.",
                  "I'm reaching out about Monday."):
            with self.subTest(s=s):
                found = self.proper(s + "\nJon")[1]
                self.assertTrue(any('set-up sentence' in m for m in found), (s, found))

    def test_rule_4_plain_sentences_pass(self):
        for s in ("Two things changed this week.", "The call can go to building once you answer.",
                  "Here is the answer, 42.", "Here is what I found.", "Three people signed up.",
                  "A few of the pages moved.", "I wanted the site back by Friday.",
                  "Here are the photos from Saturday.", "Two updates to the booking page went live today.",
                  "A few questions about pricing came in this week.", "So far the chat can't load on Safari.",
                  "I'm not so sure the call can wait."):
            with self.subTest(s=s):
                found = [m for m in self.proper(s + "\nJon")[1] if 'set-up sentence' in m]
                self.assertEqual(found, [], s)

    def test_lines_that_must_stay_passing(self):
        for s in ("Can you answer these before Monday's call at 10?",
                  "The call is at 10 AM.",
                  "Monday at 10, then.",
                  "The staging site came back at 9 and the login works.",
                  "I'll ping you when the backup finishes."):
            with self.subTest(s=s):
                self.assertEqual(self.proper(s + "\nJon")[1], [], s)

    def test_quoted_lines_and_quoted_words_are_skipped(self):
        text = ('> Three things to settle by email, call at 10:00 AM Eastern.\n'
                'You wrote "by email at 10:00 AM Eastern" and I agree.\n'
                'Monday at 10 works.\nJon')
        self.assertEqual(self.proper(text)[1], [])

    def test_code_and_urls_are_skipped(self):
        text = ('The log says:\n```\ncron at 10:00 ET, sent by email\n```\n'
                'See https://example.com/call-at-10:00 for it.\nJon')
        self.assertEqual(self.proper(text)[1], [])

    def test_one_reason_line_per_hit_names_the_words_and_the_fix(self):
        _, found = self.proper("The call is at 10:00 AM.\nJon")
        self.assertEqual(len(found), 1)
        self.assertIn('"10:00 AM" in: "The call is at 10:00 AM."', found[0])
        self.assertIn('write "10" or "10 AM"', found[0])

    def test_cli_prints_the_reason_and_exits_nonzero(self):
        import subprocess, tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as f:
            f.write(JONS_OPENING + "\nJon")
        script = str(Path(__file__).parent / 'email_voice_check.py')
        out = subprocess.run([sys.executable, script, f.name, '--strict', '--recipient', 'greg'],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 2, out.stdout)
        self.assertIn('[too_proper]', out.stdout)
        out2 = subprocess.run([sys.executable, script, f.name, '--strict', '--recipient', 'greg',
                               '--reader-elsewhere'], capture_output=True, text=True)
        self.assertNotIn('time zone next to a clock time', out2.stdout)
        self.assertIn('names the medium inside the medium', out2.stdout)


class ClockTimeAndPlaceholders(unittest.TestCase):
    def house(self, text, **kw):
        res = v.detect_llm_signals(text, strict=True, recipient=kw.pop('recipient', 'gail'), **kw)
        return [c for c, _ in res['house']], res

    def test_time_of_their_message_fails(self):
        for t in ("Thanks for your note at 1:54 AM, I read it twice.",
                  "Your message from Sunday 8 November covered three things.",
                  "The points you sent at 13:15 are all done.",
                  "About your email of Sunday, November 8: it is fixed."):
            cats, _ = self.house(t)
            self.assertIn('clock_time', cats, t)

    def test_future_times_and_other_sentences_pass(self):
        for t in ("Can we talk Thursday at 10 AM about the call?",
                  "The deploy window is 9:30 PM tonight.",
                  "Thanks for your note. The call is at 3 PM.",
                  "> your note at 1:54 AM\nDone, it is fixed.",
                  'You said "your note at 1:54 AM" earlier. It is fixed.'):
            cats, _ = self.house(t)
            self.assertNotIn('clock_time', cats, t)

    def test_team_and_chat_are_exempt(self):
        t = "Thanks for your note at 1:54 AM."
        self.assertNotIn('clock_time', self.house(t, recipient='team')[0])
        self.assertNotIn('clock_time', [c for c, _ in v.detect_llm_signals(t, strict=True, chat=True)['house']])

    def test_placeholder_in_text_fails_everywhere(self):
        t = "Apparently, [PERSON_x4ebd] deleted y'all as attendees."
        for kw in ({}, {'recipient': 'team'}, {'chat': True}):
            cats, res = self.house(t, **kw)
            self.assertIn('placeholder', cats, kw)
            self.assertEqual(res['verdict'], 'FAIL')

    def test_placeholder_in_html_fails(self):
        cats, _ = self.house("Fine words.", html="<p>Ask [EMAIL_ADDRESS_9f3a2b] soon.</p>")
        self.assertIn('placeholder', cats)

    def test_ordinary_brackets_pass(self):
        cats, _ = self.house("See [1] and [note] and [TODO] for the rest.")
        self.assertNotIn('placeholder', cats)


class GregFormattingFloor(unittest.TestCase):
    """Issue 17: a letter to Greg of 40+ words needs a real heading and a real list, and no list inside an <ol> item."""
    PLAIN = ("<p>" + " ".join(["Thanks"] * 20) + "</p><p>" + " ".join(["Which"] * 30) + "</p>")

    def cats(self, html, text=None):
        return [c for c, _ in v.house_rule_matches(text if text is not None else re.sub(r'<[^>]+>', ' ', html), recipient='greg', html=html)]

    def test_a_short_plain_letter_with_no_formatting_fails_at_forty_words(self):
        self.assertIn('format_floor', self.cats(self.PLAIN))

    def test_a_very_short_letter_is_left_alone(self):
        self.assertNotIn('format_floor', self.cats("<p>Thanks, done.</p>"))

    def test_a_heading_and_a_flat_list_pass(self):
        html = ("<h2>New time</h2><p>" + " ".join(["Pick"] * 45) + "</p><ul><li><b>Tue 3 PM</b></li><li><b>Wed 4 PM</b></li></ul>")
        cats = self.cats(html)
        self.assertNotIn('format_floor', cats)
        self.assertNotIn('format_nested_list', cats)

    def test_a_list_with_no_heading_still_fails(self):
        html = "<p>" + " ".join(["Pick"] * 45) + "</p><ul><li>Tue</li></ul>"
        self.assertIn('format_floor', self.cats(html))

    def test_a_list_nested_inside_a_numbered_question_fails(self):
        html = ("<h2>Time</h2><ol><li>When can you meet?<ul><li>Tue 3 PM</li><li>Wed 4 PM</li></ul></li></ol>")
        self.assertIn('format_nested_list', self.cats(html))
        flat = "<h2>Time</h2><ol><li>When can you meet?</li></ol><ul><li>Tue 3 PM</li></ul>"
        self.assertNotIn('format_nested_list', self.cats(flat))

    def test_other_recipients_have_no_floor(self):
        res = v.house_rule_matches(re.sub(r'<[^>]+>', ' ', self.PLAIN), recipient='team', html=self.PLAIN)
        self.assertNotIn('format_floor', [c for c, _ in res])


if __name__ == '__main__':
    unittest.main()
