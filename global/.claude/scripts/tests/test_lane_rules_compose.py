"""lane_rules_compose.py: a lane gets core plus the parts its name, folder, prompt or connectors might need."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "lane_rules_compose.py"
PARTS = ["core", "mail", "browser", "streams", "coop", "fleet"]


def rules_dir(tmp):
    d = Path(tmp) / "lane-rules"
    d.mkdir(exist_ok=True)
    for p in PARTS:
        (d / f"{p}.md").write_text(f"## {p}\n\n- rule text of {p}\n")
    (d / "key-rules-lane.txt").write_text("## Three rules\n\n- keep them in view\n")
    return d


ROUTES = """# Routes

## Cloudflare dashboard (Harmonic Egg, example.org)

- 2026-01-01 | a visible window passed the check | WORKED | note

## Portainer production (example co-op)

- 2026-01-02 | the API with a cached token | WORKED | note

## GitHub (orgs and accounts)

- 2026-01-03 | gh with the CLI token | WORKED | note
"""


def run(prompt, connectors="off", folder="/home/u/repos/ScriptHammer", missing_prompt=False, routes=None, keywords=None, rules="auto"):  # rules="auto": the keyword picking; None: the default (core only)
    with tempfile.TemporaryDirectory() as tmp:
        d = rules_dir(tmp)
        rf = Path(tmp) / "routes.md"
        if routes is not None:
            rf.write_text(routes)
        kf = Path(tmp) / "keywords.json"  # never the live private file: a missing one adds no words
        if keywords is not None:
            kf.write_text(keywords)
        # a missing routes file means no routes section, never the live one
        env = {**os.environ, "HUB_ROUTES_FILE": str(rf), "LANE_RULES_KEYWORDS": str(kf)}
        pf = Path(tmp) / ("nope.md" if missing_prompt else "prompt.md")
        if not missing_prompt:
            pf.write_text(prompt)
        out = Path(tmp) / "rules.md"
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--name", "x", "--dir", folder, "--connectors", connectors,
                            "--prompt", str(pf), "--out", str(out), "--rules-dir", str(d)] + (["--rules", rules] if rules else []),
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip().split(","), out.read_text()


class ComposeTest(unittest.TestCase):
    def test_plain_code_lane_gets_core_only(self):
        parts, text = run("Fix the failing parser test and open a pull request.")
        self.assertEqual(parts, ["core"])
        self.assertIn("rule text of core", text)
        self.assertNotIn("rule text of mail", text)
        self.assertIn("not loaded: mail, browser, streams, coop, fleet", text.splitlines()[0])
        self.assertNotIn("keep them in view", text)  # the key rules block is repeated by the event hook, not pasted

    def test_connectors_on_adds_mail(self):
        self.assertEqual(run("Fix a bug.", connectors="on")[0], ["core", "mail"])

    def test_each_trigger_adds_its_part(self):
        cases = {"Draft a reply in Gmail": "mail", "Fill the Lever job form in the browser": "browser",
                 "Check the Twitch stream and the band songs": "streams", "Update the Nextcloud co-op wiki": "coop",
                 "Edit lane.sh and the dispatcher": "fleet"}
        for prompt, part in cases.items():
            parts, text = run(prompt)
            self.assertIn(part, parts, prompt)
            self.assertIn(f"rule text of {part}", text)

    def test_workspace_folder_does_not_add_fleet(self):
        for folder in ("/home/u/repos", "/home/u/repos/hub"):
            self.assertEqual(run("Count the repos.", folder=folder)[0], ["core"], folder)

    def test_task_text_cuts_at_the_tools_heading(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import lane_rules_compose as m
        text = "Fix the parser.\n\n## Tools you already have for this job\n\n- gmail_api.py: drafts in Gmail\n"
        self.assertEqual(m.task_text(text), "Fix the parser.\n\n")
        self.assertEqual(m.task_text("no heading here, gmail"), "no heading here, gmail")

    def test_a_trigger_word_below_the_tools_heading_loads_nothing_above_it_does(self):
        tools = "\n\n## Tools you already have for this job\n\n- gmail_api.py: drafts in Gmail\n"
        self.assertEqual(run("Fix the parser." + tools)[0], ["core"])
        self.assertIn("mail", run("Check the Gmail thread." + tools)[0])
        self.assertIn("mail", run("Check the Gmail thread, no tools list.")[0])  # no heading: the whole text counts

    def test_mail_words_draft_and_calendar_alone_do_not_load_mail(self):
        for prompt in ("Write a draft of the plan.", "Add it to the calendar.", "A draft and the calendar, then a reply to Sam."):
            self.assertEqual(run(prompt)[0], ["core"], prompt)
        self.assertIn("mail", run("Read the gmail thread.")[0])

    def test_r49_words_inside_other_words_load_nothing_extra(self):
        # Rules pass R49: lever, sign-in, log-in and co-op matched "clever", "dialog in", "aggregate" and "scoop"; resume needed a job word;
        # bare email and inbox loaded the mail part for any code lane that mentions an email address field.
        for prompt in ("A clever fix.", "Open the dialog in the app.", "Aggregate the counts.", "Pick up the scoop.", "Resume the lane.",
                       "Validate the email field.", "Show the inbox count in the header."):
            self.assertEqual(run(prompt)[0], ["core"], prompt)

    def test_r49_real_triggers_still_load_their_part(self):
        cases = {"A gmail draft": "mail", "Sign in to GoDaddy": "browser", "Apply to the job": "browser", "Fill the Lever form": "browser",
                 "Fix the resume upload": "browser", "Use the fleet browser": "browser", "Nextcloud Deck card": "coop", "The co-op call": "coop",
                 "Write the client email": "mail", "Send an email to Greg": "mail"}
        for prompt, part in cases.items():
            self.assertIn(part, run(prompt)[0], prompt)

    def test_r49_a_browser_driver_word_needs_the_fleet(self):
        self.assertEqual(run("Install playwright for the unit tests.")[0], ["core"])
        self.assertIn("browser", run("Drive the fleet through playwright on 9334.")[0])

    def test_missing_prompt_gets_every_part(self):
        self.assertEqual(run("", missing_prompt=True)[0], PARTS)

    def test_private_words_add_parts_and_the_public_list_holds_no_names(self):
        # Placeholder words stand in for the client names that live in ~/.config/afa/lane-rules-keywords.json.
        prompt = "Reply about the zebracorp account."
        self.assertEqual(run(prompt)[0], ["core"])
        parts, text = run(prompt, keywords='{"coop": ["zebracorp"], "mail": ["\\\\bquokka\\\\b"]}')
        self.assertIn("coop", parts)
        self.assertNotIn("mail", parts)
        self.assertIn("mail", run("The quokka rota.", keywords='{"mail": ["\\\\bquokka\\\\b"]}')[0])

    def test_a_bad_or_unknown_private_entry_is_skipped_not_fatal(self):
        for bad in ("not json", '["a"]', '{"nonsense": ["zebracorp"]}', '{"coop": ["(unclosed", 5]}', '{"coop": "zebracorp"}'):
            self.assertEqual(run("Reply about the zebracorp account.", keywords=bad)[0], ["core"], bad)

    def test_the_public_trigger_lists_name_no_client_or_person(self):
        src = SCRIPT.read_text()
        start, end = src.index("TRIGGERS = {"), src.index("# Client, organisation")
        lists = src[start:end].lower()
        # Made-up names stand in for the real ones; the live private file (when this machine has one) is checked too,
        # so a real name pasted into the public lists fails here without being written into this test.
        words = {"client-a", "person-b"}
        live = Path(os.path.expanduser("~/.config/afa/lane-rules-keywords.json"))
        try:
            data = json.loads(live.read_text())
        except (OSError, ValueError):
            data = {}
        for entries in (data.values() if isinstance(data, dict) else ()):
            for entry in (entries if isinstance(entries, list) else ()):
                if isinstance(entry, str):
                    words.update(w for w in re.split(r"[^a-z0-9]+", re.sub(r"\\[a-z]", " ", entry.lower())) if len(w) >= 4)
        for word in sorted(words):
            self.assertNotIn(word, lists)

    def test_routes_for_a_site_the_prompt_names_ride_along(self):
        _, text = run("Add a DNS record in the Cloudflare dashboard.", routes=ROUTES)
        self.assertIn("## Routes that worked or failed before (hub/routes.md)", text)
        self.assertIn("a visible window passed the check", text)
        self.assertNotIn("the API with a cached token", text)
        self.assertNotIn("gh with the CLI token", text)

    def test_routes_match_on_a_name_in_the_section_heading_parentheses(self):
        _, text = run("Check the Harmonic Egg site.", routes=ROUTES)
        self.assertIn("a visible window passed the check", text)

    def test_no_routes_section_when_nothing_matches_or_there_is_no_file(self):
        for routes in (ROUTES, None):
            _, text = run("Fix the failing parser test.", routes=routes)
            self.assertNotIn("Routes that worked or failed before", text)
        _, text = run("Add a DNS record in the Cloudflare dashboard.", routes=None)
        self.assertNotIn("Routes that worked or failed before", text)

    def test_site_words_match_whole_words_only(self):
        _, text = run("Review the githubbing helper.", routes=ROUTES)
        self.assertNotIn("gh with the CLI token", text)
        _, text = run("Open a GitHub pull request.", routes=ROUTES)
        self.assertIn("gh with the CLI token", text)

    def test_all_flag_and_missing_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = rules_dir(tmp)
            out = Path(tmp) / "r.md"
            subprocess.run([sys.executable, "-I", str(SCRIPT), "--all", "--out", str(out), "--rules-dir", str(d)], check=True)
            t = out.read_text()
            self.assertTrue(all(f"rule text of {p}" in t for p in PARTS))
            self.assertNotIn("not loaded", t)
            (d / "core.md").unlink()
            r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--all", "--out", str(out), "--rules-dir", str(d)],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)


def run_rules(spec, prompt="Check the browser sign-in page and the draft in Gmail, then the calendar.", name="x"):
    """Run with --rules SPEC (None: no option). Returns (returncode, stderr, stdout parts, text or None)."""
    with tempfile.TemporaryDirectory() as tmp:
        d = rules_dir(tmp)
        kf = Path(tmp) / "keywords.json"
        env = {**os.environ, "HUB_ROUTES_FILE": str(Path(tmp) / "none.md"), "LANE_RULES_KEYWORDS": str(kf)}
        pf = Path(tmp) / "prompt.md"
        pf.write_text(prompt)
        out = Path(tmp) / "rules.md"
        cmd = [sys.executable, "-I", str(SCRIPT), "--name", name, "--dir", "/home/u/repos/proj", "--prompt", str(pf),
               "--out", str(out), "--rules-dir", str(d)]
        if spec is not None:
            cmd += ["--rules", spec]
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        return r.returncode, r.stderr, r.stdout.strip().split(","), (out.read_text() if out.exists() else None)


class RulesOptionTest(unittest.TestCase):
    def test_named_parts_load_exactly_and_warn(self):
        rc, _, parts, text = run_rules("mail,coop", prompt="Open the browser and log in.")
        self.assertEqual(rc, 0)
        self.assertEqual(parts, ["core", "mail", "coop"])
        self.assertIn("rule text of coop", text)
        self.assertNotIn("rule text of browser", text)
        head = text.splitlines()[0]
        self.assertTrue(head.startswith("<!-- lane rules parts loaded: core, mail, coop; not loaded: browser, streams, fleet"), head)
        self.assertIn("<!-- not loaded, but the prompt mentions: browser (", text)
        self.assertIn("read hub/lane-rules/browser.md if the work needs it -->", text)

    def test_none_is_core_only(self):
        rc, _, parts, text = run_rules("none")
        self.assertEqual((rc, parts), (0, ["core"]))
        self.assertNotIn("rule text of mail", text)
        self.assertIn("not loaded, but the prompt mentions: mail (", text)

    def test_all_equals_all_flag(self):
        _, _, parts, text = run_rules("all")
        self.assertEqual(parts, PARTS)
        self.assertNotIn("not loaded", text)

    def test_no_option_is_core_only_and_warns(self):
        a = run_rules("core")
        b = run_rules(None)
        self.assertEqual((a[2], a[3]), (b[2], b[3]))
        self.assertEqual(b[2], ["core"])
        self.assertIn("but the prompt mentions", b[3])

    def test_auto_still_picks_by_keyword(self):
        _, _, parts, text = run_rules("auto")
        self.assertIn("mail", parts)
        self.assertNotIn("but the prompt mentions", text)

    def test_default_with_connectors_on_still_loads_mail(self):
        _, text = run("Fix the parser.", connectors="on", rules=None)
        self.assertIn("rule text of mail", text)

    def test_default_adds_no_routes_but_auto_and_all_do(self):
        _, text = run("Add a DNS record in the Cloudflare dashboard.", routes=ROUTES, rules=None)
        self.assertNotIn("Routes that worked or failed before", text)
        for spec in ("auto", "all"):
            _, text = run("Add a DNS record in the Cloudflare dashboard.", routes=ROUTES, rules=spec)
            self.assertIn("Routes that worked or failed before", text)

    def test_unknown_part_exits_2_and_writes_nothing(self):
        rc, err, _, text = run_rules("mail,bogus")
        self.assertEqual(rc, 2)
        self.assertIsNone(text)
        self.assertIn("bogus", err)
        for p in PARTS[1:]:
            self.assertIn(p, err)

    def test_hit_words_lower_case_and_at_most_four(self):
        prompt = "Gmail GMAIL inbox Draft calendar newsletter recruiter invoice outreach"
        _, _, _, text = run_rules("none", prompt=prompt)
        line = [x for x in text.splitlines() if "prompt mentions: mail" in x][0]
        words = re.search(r"mail \(([^)]*)\)", line).group(1).split(", ")
        self.assertLessEqual(len(words), 4)
        self.assertGreaterEqual(len(words), 1)
        self.assertEqual(words, [w.lower() for w in words])

    def test_pick_keeps_its_return(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import lane_rules_compose as m
        self.assertEqual(m.pick("x", "", "off", "plain fix"), ["core"])
        self.assertIn("mail", m.pick_hits("x", "", "off", "the gmail thread"))


if __name__ == "__main__":
    unittest.main()
