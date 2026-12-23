#!/usr/bin/env python3
"""twilio_sign_in.py: Jonathan's own Twilio sign-in in the port-9334 fleet window, step by step. Sign-in only. | Use when: a lane must read console.twilio.com (or SendGrid through Twilio's unified login) and the identity guard would refuse a hand-written script that types his address.

    python3 ~/.claude/scripts/twilio_sign_in.py ident [screenshot.png]
        Opens a tab through the browser's own /json/new, types his address into https://www.twilio.com/login (and
        nowhere else), presses Continue, and prints what the next page offers (text and buttons, addresses masked).
    python3 ~/.claude/scripts/twilio_sign_in.py ident --page sendgrid [screenshot.png]
        Same, on https://login.sendgrid.com/login/identifier, into input[name=username]. Runs only while
        ~/.config/afa/identity-guard.json holds "twilio_sign_in_pages": ["sendgrid"]; without that key it prints a
        BLOCKED line and exits non-zero before it opens a tab or reads his address. --page twilio is the default.
    python3 ~/.claude/scripts/twilio_sign_in.py pages
        Prints which pages ident may use right now. Opens no tab and reads no address.
    python3 ~/.claude/scripts/twilio_sign_in.py click "<button or link text>" [screenshot.png]
        On the tab ident left open, presses the ONE control whose text matches (case-insensitive, whole text), for
        example "Forgot password" or "Use authenticator", and prints the next page the same way.
    python3 ~/.claude/scripts/twilio_sign_in.py code <otp-name> [screenshot.png]
        On that tab, types the six-digit code from otp_code.py <otp-name> (the code is never printed) into the code
        box and presses Continue / Verify.
    python3 ~/.claude/scripts/twilio_sign_in.py mailcode [screenshot.png]
        On that tab, waits for a new Twilio mail with a six-digit code in his Gmail (through gmail_api.py), types it
        and presses Continue / Verify. The code is never printed.
    python3 ~/.claude/scripts/twilio_sign_in.py close
        Closes the tab this script opened.

His address comes from the same place the identity guard reads it (~/.claude.json oauthAccount); it is read inside
the script and never printed or put on a command line. Same pattern as kickstarter_sign_in.py. Listed under
allow_scripts in ~/.config/afa/identity-guard.json on Jonathan's word (28 Nov 2026, "yes"). It never fills anything
but the address field and the code box, and presses only Continue, Verify or the one control named to `click`.
"""
import asyncio, base64, json, os, re, subprocess, sys, time, urllib.request

import websockets

BASE = "http://127.0.0.1:9334"
LOGIN = "https://www.twilio.com/login"
SENDGRID_LOGIN = "https://login.sendgrid.com/login/identifier"
GUARD_CONFIG = os.path.expanduser("~/.config/afa/identity-guard.json")
STATE = os.path.expanduser("~/.claude/state/out/twilio-sign-in-tab.json")
GMAIL = [sys.executable, os.path.expanduser("~/.claude/scripts/gmail_api.py"), "messages-list", "--limit", "5",
         "from:twilio.com newer_than:1d"]
MAIL_RE = re.compile(r"^MSG (\S+) \|.*$", re.M)
OTP = os.path.expanduser("~/.claude/scripts/otp_code.py")
MASK = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def address():
    with open(os.path.expanduser("~/.claude.json")) as f:
        a = json.load(f).get("oauthAccount", {}).get("emailAddress", "")
    if "@" not in a:
        sys.exit("BLOCKED no address in ~/.claude.json oauthAccount")
    return a


def mask(t):
    return MASK.sub("[email]", t)


def open_tab(url=LOGIN):
    req = urllib.request.Request(f"{BASE}/json/new?{url}", method="PUT")
    tab = json.load(urllib.request.urlopen(req))
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump({"id": tab["id"], "ws": tab["webSocketDebuggerUrl"]}, open(STATE, "w"))
    return tab


def saved_tab():
    try:
        s = json.load(open(STATE))
    except OSError:
        sys.exit("BLOCKED no tab saved: run ident first")
    ids = {t["id"] for t in json.load(urllib.request.urlopen(f"{BASE}/json/list"))}
    if s["id"] not in ids:
        sys.exit("BLOCKED the saved tab is gone: run ident again")
    return s


class Page:
    def __init__(self, ws):
        self.ws, self.n = ws, 0

    async def call(self, method, params=None):
        self.n += 1
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params or {}}))
        while True:
            m = json.loads(await self.ws.recv())
            if m.get("id") == self.n:
                return m.get("result", {})

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        return r.get("result", {}).get("value")

    async def wait_for(self, expr, secs):
        for _ in range(secs):
            if await self.js(expr):
                return True
            await asyncio.sleep(1)
        return False

    async def type_into(self, selector, text):
        await self.js(f"(()=>{{const e=document.querySelector({json.dumps(selector)}); e.focus(); e.select && e.select()}})()")
        await self.call("Input.insertText", {"text": text})

    async def click_text(self, pattern):
        """Press the one visible button or link whose whole text matches pattern (a regex source)."""
        return await self.js("(()=>{const re=new RegExp(" + json.dumps("^(" + pattern + ")$") + ",'i');"
                             "const c=[...document.querySelectorAll('button,a,[role=button]')]"
                             ".filter(b=>re.test(b.innerText.trim().replace(/\\s+/g,' ')) && b.offsetParent && !b.disabled);"
                             "if(c.length!==1) return c.length; c[0].click(); return 'clicked'})()")

    async def describe(self, shot):
        await asyncio.sleep(5)
        r = await self.call("Page.captureScreenshot", {"format": "png"})
        os.makedirs(os.path.dirname(shot), exist_ok=True)
        open(shot, "wb").write(base64.b64decode(r["data"]))
        where = await self.js("location.href.split('?')[0] + ' | ' + document.title")
        text = await self.js("document.body.innerText.replace(/\\s+/g,' ').slice(0,900)")
        ctrls = await self.js("[...document.querySelectorAll('a,button,[role=button],input')].filter(e=>e.offsetParent)"
                              ".map(e=>(e.innerText||e.getAttribute('aria-label')||e.type||e.name||'').trim().replace(/\\s+/g,' '))"
                              ".filter(Boolean).slice(0,30).join(' | ')")
        print(f"AT {where}\nTEXT {mask(text or '')}\nCONTROLS {mask(ctrls or '')}\nSCREENSHOT {shot}")


EMAIL_BOX = "input[type=email], input[name=email], input[name*=email i]:not([name*=code i])"
SENDGRID_BOX = "input[name=username]"
# page name -> (login URL, address box). Twilio is the default and always allowed; every other page needs its name
# in "twilio_sign_in_pages" in the guard config (the hub adds and removes that key).
PAGES = {"twilio": (LOGIN, EMAIL_BOX), "sendgrid": (SENDGRID_LOGIN, SENDGRID_BOX)}
CODE_BOX = "input[autocomplete=one-time-code], input[name*=code i], input[name*=otp i], input[inputmode=numeric], input[type=tel]"
GO = "continue|verify|submit|log in|sign in|next"


def allowed_pages():
    """Page names ident may use now: twilio always, others only when the guard config lists them. Never reads the address."""
    try:
        with open(GUARD_CONFIG) as f:
            listed = json.load(f).get("twilio_sign_in_pages", [])
    except (OSError, ValueError, AttributeError):
        listed = []
    if not isinstance(listed, list):
        listed = []
    return [n for n in PAGES if n == "twilio" or n in listed]


def split_page(argv):
    """Take --page NAME out of argv. Returns (name, rest); name is 'twilio' when the flag is absent."""
    rest, name, i = [], "twilio", 0
    while i < len(argv):
        if argv[i] == "--page":
            if i + 1 >= len(argv):
                sys.exit("BLOCKED --page needs a page name")
            name, i = argv[i + 1], i + 2
        else:
            rest.append(argv[i])
            i += 1
    return name, rest


def otp_for(name):
    return subprocess.run([sys.executable, OTP, name], capture_output=True, text=True).stdout.strip()


def mail_ids():
    return {m for m in re.findall(r"^MSG (\S+) \|", subprocess.run(GMAIL, capture_output=True, text=True).stdout, re.M)}


def mail_code(seen):
    """Newest Twilio mail not in seen that holds a six-digit code (subject line or body snippet from messages-list)."""
    out = subprocess.run(GMAIL, capture_output=True, text=True).stdout
    for line in out.splitlines():
        m = re.match(r"MSG (\S+) \|", line)
        if m and m.group(1) not in seen:
            c = re.search(r"\b(\d{6})\b", line)
            if c:
                return c.group(1)
    return None


async def main():
    page, argv = split_page(sys.argv)
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd = argv[1]
    if cmd == "pages":
        print("allowed pages: " + ", ".join(allowed_pages()))
        return 0
    if cmd == "ident":
        if page not in PAGES:
            print(f"BLOCKED unknown page {page!r}; known pages: {', '.join(PAGES)}")
            return 1
        if page not in allowed_pages():
            print(f"BLOCKED page {page!r} is not allowed: identity-guard.json has no twilio_sign_in_pages entry for it")
            return 1
    login_url, email_box = PAGES[page] if page in PAGES else PAGES["twilio"]
    if cmd == "close":
        s = saved_tab()
        print(urllib.request.urlopen(f"{BASE}/json/close/{s['id']}").read().decode())
        return 0
    shot_i = {"ident": 2, "click": 3, "code": 3, "mailcode": 2}.get(cmd, 2)
    shot = argv[shot_i] if len(argv) > shot_i else os.path.expanduser(f"~/.claude/state/out/twilio-sign-in-{cmd}.png")
    addr = ""
    if cmd == "ident":
        addr = address()
        tab = open_tab(login_url)
        ws_url = tab["webSocketDebuggerUrl"]
    else:
        ws_url = saved_tab()["ws"]
    async with websockets.connect(ws_url, max_size=50_000_000) as ws:
        p = Page(ws)
        await p.call("Page.bringToFront")
        if cmd == "ident":
            await asyncio.sleep(5)
            if not await p.wait_for(f"!!document.querySelector({json.dumps(email_box)})", 20):
                await p.describe(shot)
                print("BLOCKED no email box on the login page")
                return 1
            await p.type_into(email_box, addr)
            print("address typed")
            for _ in range(45):
                if await p.click_text("continue") == "clicked":
                    break
                await asyncio.sleep(1)
            else:
                await p.describe(shot)
                print("BLOCKED Continue never became pressable (45 s)")
                return 1
            print("Continue pressed")
        elif cmd == "click":
            r = await p.click_text(re.escape(argv[2]))
            print(f"click {argv[2]!r}: {r}")
            if r != "clicked":
                await p.describe(shot)
                print("BLOCKED the text did not match exactly one visible control")
                return 1
        elif cmd in ("code", "mailcode"):
            if cmd == "code":
                code = otp_for(argv[2])
            else:
                seen = mail_ids()
                code, deadline = None, time.time() + 300
                while time.time() < deadline and not code:
                    code = mail_code(seen)
                    if not code:
                        await asyncio.sleep(5)
            if not code or not code.isdigit():
                print("BLOCKED no code to type")
                return 1
            if not await p.wait_for(f"!!document.querySelector({json.dumps(CODE_BOX)})", 15):
                await p.describe(shot)
                print("BLOCKED no code box on this page")
                return 1
            await p.type_into(CODE_BOX, code)
            await asyncio.sleep(1)
            await p.click_text(GO)
            print("code typed, submitted")
        else:
            sys.exit(__doc__)
        await p.describe(shot)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
