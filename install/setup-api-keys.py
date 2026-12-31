#!/usr/bin/env python3
"""Guide provider signup and store new credentials without making API calls."""

import argparse
import getpass
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import termios
import warnings
import shutil
from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    slug: str
    name: str
    url: str
    steps: str
    files: tuple
    note: str = "session available; choose model"
    optional: bool = False
    paid: bool = False   # 0.69.0: = registry tier paid (refused free use when re-probed 2026-12-02)
    legacy_files: tuple = ()   # harmonica T1: pre-PAT credential files a provider outgrew (Kilo)
    auth: str = "key"    # Plan A Task 4: "key" (paste files) | "login" (run login_cmd; no files)
    login_cmd: tuple = ()


def _paid_emoji() -> str:
    """EMOJI_PAID from config/emoji.sh — the one emoji source the picker and remote-session.sh
    read too; this installer stays standalone, so it reads the line instead of importing bin/."""
    try:
        text = (Path(__file__).resolve().parent.parent / "config" / "emoji.sh").read_text(encoding="utf-8")
        m = re.search(r'^EMOJI_PAID="([^"]*)"', text, re.M)
        return m.group(1) if m else "💳"
    except OSError:
        return "💳"


PAID_LABEL = f"{_paid_emoji()} paid — fails without credits"   # same text as remote-session.sh / the csl picker


# Flat filenames match existing credentials. No secrets or inferred model access here.
PROVIDERS = (
    Provider("gemini", "Google Gemini", "https://aistudio.google.com/apikey",
             "Sign in, choose Create API key, and select a project with free-tier access.",
             ("gemini",), "session available"),
    Provider("agy", "Antigravity (Google sign-in)", "https://antigravity.google/product/antigravity-cli",
             "Choose Sign in: agy opens your "
             "browser for your Google account. A new account may first need verifying in the browser. "
             "This is separate from the Gemini API key above and has its own weekly quota.",
             (), "dispatch only; its own weekly quota", auth="login", login_cmd=("agy", "login")),
    Provider("groq", "Groq", "https://console.groq.com/keys",
             "Create an account, then Create API Key. Name it Local Agents. Free-tier tokens-per-"
             "minute limits are per model, and some (gpt-oss-120b: 8000 TPM) are smaller than Claude "
             "Code's own prompt, so those models answer 413 \"Request too large\".",
             ("groq",), "session available"),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/settings/keys",
             "Create Key, name it Local Agents. Later, select only explicitly free models.",
             ("openrouter",), "session available"),
    Provider("cloudflare", "Cloudflare Workers AI", "https://dash.cloudflare.com/profile/api-tokens",
             "Create Token with Account > Workers AI > Read and Edit for your account.\n"
             "Copy Account ID from the account dashboard (Workers AI > Use REST API).",
             ("cloudflare", "cloudflare-account-id"), "session available"),
    Provider("mistral", "Mistral", "https://console.mistral.ai/home?profile_dialog=api-keys",
             "Sign up, open API Keys in your profile, and create a Studio key. The Free plan's "
             "API access ends 2027-01-01 (HTTP 402 after that unless you add pay-as-you-go credits).",
             ("mistral",), paid=True),
    Provider("zai", "Z.AI", "https://z.ai/manage-apikey/apikey-list",
             "Create an API key. Later, use only models currently listed as zero-priced. A key with no "
             "balance or resource package answers \"Insufficient balance\" (code 1113) on every model.",
             ("zai",)),
    Provider("siliconflow", "SiliconFlow", "https://cloud.siliconflow.com/account/ak",
             "Sign up, then Create API Key. Later, select a zero-priced model. An account with a zero "
             "balance was refused (402 \"balance is insufficient\") even on a zero-priced model.",
             ("siliconflow",), paid=True),
    Provider("llm7", "LLM7", "https://dash.llm7.io",
             "Sign in to the dashboard and create or copy your API token. Claude-family and other paid "
             "models need balance (402); pick one of the free models. Free models have a DAILY token "
             "quota (429 \"Daily token quota exceeded\").", ("llm7",), paid=True),
    Provider("kilo", "Kilo", "https://app.kilo.ai",
             "Sign in to your personal account. Open Your Profile; copy the API key at the bottom.",
             ("kilo",), legacy_files=("kilo-legacy-api-key",)),
    Provider("vercel", "Vercel AI Gateway",
             "https://vercel.com/d?title=AI+Gateway+API+Keys&to=%2F%5Bteam%5D%2F~%2Fai-gateway%2Fapi-keys",
             "Vercel requires a CREDIT CARD ON FILE before the gateway serves ANY request, "
             "free credits included (403 \"requires a valid credit card\" otherwise). Add one under "
             "Billing first, then select your team and Create key in AI Gateway.",
             ("vercel",), "credit card required, even for free credits", paid=True),
    Provider("sambanova", "SambaNova", "https://cloud.sambanova.ai/dashboard",
             "Sign up, open API Keys, and create a key. Without a payment method on file it answers "
             "402 \"A payment method is required\".",
             ("sambanova",), "optional credits; choose model", True),
    Provider("cerebras", "Cerebras", "https://cloud.cerebras.ai/platform/",
             "Open API Keys and create a key. Check current trial or account credits.",
             ("cerebras",), "optional trial; session available", True, paid=True),
    Provider("nvidia", "NVIDIA", "https://build.nvidia.com/settings/api-keys",
             "Sign in, then generate an API key. Check the account's available API credits.",
             ("nvidia",), "account credits; session available", True),
    Provider("streamlake", "Streamlake", "https://console.streamlake.ai/console/wanqing/api-key",
             "Sign in, open API Keys, and create a key. Check account billing.",
             ("streamlake",), "account billing; session available", True),
    Provider("huggingface", "Hugging Face", "https://huggingface.co/settings/tokens",
             "Create a fine-grained token with \"Make calls to Inference Providers\". Free accounts get "
             "no monthly credits (PRO: $2/month); calls fail with 402 once credits run out.",
             ("huggingface",), "paid credits; choose model", True, paid=True),
    Provider("meta", "Meta Model API (Muse)", "https://dev.meta.ai",
             "Sign in at dev.meta.ai with a Meta account, open the Model API dashboard, add a "
             "payment method (pay-as-you-go), then Create API key; keys start with LLM_.",
             ("meta",), "dispatch only; pay-as-you-go, billed per token", paid=True),
    Provider("unorouter", "UnoRouter", "https://unorouter.com",
             "Sign up with email (no card), open API Keys, and create a key. Only models ending in :free "
             "are free, at 1 request per minute per model. A 403 consent_required means you must accept "
             "that model's providers in the dashboard first.",
             ("unorouter",), "dispatch only; :free models, 1 request/min each"),
    Provider("moonshot", "Moonshot (Kimi API)", "https://platform.kimi.ai/console/api-keys",
             "Sign in, add balance (a $1 minimum top-up is required before ANY API call), then create an "
             "API key. Kimi K3.1 Pro costs $2 in / $10 out per million tokens.",
             ("moonshot",), "dispatch only; $1 minimum top-up, billed per token", paid=True),
    Provider("radeon", "AMD Radeon Cloud (Token Factory)", "https://developer.amd.com.cn/radeon/tokenfactory",
             "China site: sign up with email and a phone number (phone verification required, +86 is the "
             "default). Redeem the free credits once in Token Factory, then create an API key (rc-...). "
             "Free models are capped per day (resets 00:00 Beijing time) and at 20 requests per minute.",
             ("radeon",), "dispatch only; free daily cap, phone verification"),
)


# The accounts every new user is pointed at first, in this order (user, 2026-12-29); the rest
# are optional and stay reachable later through `csl setup-remote`.
RECOMMENDED = ("nvidia", "agy", "gemini")


def recommended_providers():
    by_slug = {p.slug: p for p in PROVIDERS}
    return [by_slug[s] for s in RECOMMENDED]


def _is_wsl():
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def url_opener():
    """The argv prefix that opens a URL in the user's browser, or None (print the URL instead).
    LA_URL_OPENER wins. WSL has no Linux desktop, so it hands the URL to Windows (wslview, else
    explorer.exe) — xdg-open/gio there fail with "Operation not supported"."""
    if os.environ.get("LA_URL_OPENER"):
        return [os.environ["LA_URL_OPENER"]]
    if sys.platform == "darwin":
        return ["open"]
    names = ("wslview", "explorer.exe") if _is_wsl() else ("xdg-open",)
    for name in names:
        found = shutil.which(name)
        if found:
            return [found]
    return None


def _agy_install_hint(url):
    if sys.platform == "darwin":
        return "agy is not installed. Install with: brew install --cask antigravity-cli, then: csl setup-remote"
    return f"agy is not installed. Install the Antigravity CLI from {url}, then: csl setup-remote"


class StoreError(Exception):
    """Safe, value-free diagnostic suitable for displaying to the user."""


class Store:
    def __init__(self, path):
        self.path = Path(path).expanduser().absolute()
        self.fd = None

    def __enter__(self):
        # Refuse symlink traversal, including a symlink in a parent directory.
        if self.path.resolve() != self.path:
            raise StoreError("Credential directory must not contain symlinks.")
        try:
            self.fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return self
        info = os.fstat(self.fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            os.close(self.fd)
            self.fd = None
            raise StoreError("Credential directory must be owned by you with mode 700; no permissions changed.")
        return self

    def __exit__(self, *args):
        if self.fd is not None:
            os.close(self.fd)

    def state(self, name):
        if self.fd is None:
            return "missing"
        try:
            info = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return "missing"
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or info.st_nlink != 1):
            return "protected"
        return "saved" if info.st_size else "empty (kept)"

    def status(self, provider):
        states = [self.state(name) for name in provider.files]
        if all(s == "saved" for s in states):
            return "saved / not tested"
        if all(s == "missing" for s in states):
            return "missing"
        return "partial / kept" if "saved" in states else "check files / kept"

    def save_new(self, name, value):
        if name not in {n for p in PROVIDERS for n in p.files}:
            raise StoreError("Unknown credential filename.")
        validate_value(name, value)
        if self.fd is None:
            try:
                self.path.mkdir(mode=0o700)
            except FileExistsError:
                pass
            self.__enter__()
        temp = ".setup-" + secrets.token_hex(12)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.fd)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(value.encode("ascii") + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            # Atomic publish without replacement: even concurrent additions are preserved.
            os.link(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd,
                    follow_symlinks=False)
        except FileExistsError:
            raise StoreError("A file already exists; it was kept.") from None
        finally:
            os.unlink(temp, dir_fd=self.fd)
        os.fsync(self.fd)

    # --- harmonica T1 primitives (plan 2026-12-21-api-keys-harmonica-ux) ---

    # Secondary keys THIS wizard created. A NAME pattern never makes a file deletable: QC 2026-12-22
    # showed `<slug>-<anything>` also matches foreign credentials (nvidia-2, cloudflare-workers-ai).
    MANAGED = ".wizard-secondaries"

    @staticmethod
    def _secondary_shape(name):
        """`<known-slug>-<label>` with a clean label and not a primary file. Shape alone grants nothing."""
        primaries = {n for q in PROVIDERS for n in q.files}
        return name not in primaries and any(
            name.startswith(p.slug + "-") and re.fullmatch(r"[a-z0-9-]{1,40}", name[len(p.slug) + 1:])
            for p in PROVIDERS)

    def _managed(self):
        """Secondary names recorded by save_secondary. Fails closed: a missing, foreign-owned,
        group/other-accessible or unreadable manifest means 'the wizard created nothing'."""
        if self.fd is None:
            return set()
        try:
            fd = os.open(self.MANAGED, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=self.fd)
        except OSError:
            return set()
        with os.fdopen(fd, "r", encoding="ascii", errors="replace") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                return set()
            return {line.strip() for line in stream if self._secondary_shape(line.strip())}

    def _write_managed(self, names):
        temp = ".setup-" + secrets.token_hex(12)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.fd)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write("".join(n + "\n" for n in sorted(names)).encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.MANAGED, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        except OSError:
            try:
                os.unlink(temp, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            raise
        os.fsync(self.fd)

    def delete(self, name):
        """Remove one saved credential file: a primary, a declared legacy file, or a secondary
        this wizard recorded. Anything else (including foreign `<slug>-x` files) raises; the
        file is only unlinked after the same state() guard the UI shows."""
        primary = {n for p in PROVIDERS for n in p.files}
        legacy = {n for p in PROVIDERS for n in p.legacy_files}
        managed = self._managed()
        if name not in primary | legacy | managed:
            raise StoreError("Unknown credential filename.")
        if self.state(name) not in ("saved", "empty (kept)"):
            raise StoreError("Nothing deletable: the file is missing or protected.")
        if name in managed:
            # Forget it BEFORE unlinking: a failed unlink leaves the file unmanaged (safe),
            # never a stale entry that would later adopt a foreign file reusing the name.
            self._write_managed(managed - {name})
        os.unlink(name, dir_fd=self.fd)
        os.fsync(self.fd)

    def save_replace(self, name, value):
        """Overwrite one PRIMARY credential atomically (temp + os.replace, 0600).
        Reachable only from the double-confirmed dialog — never from the wizard."""
        if name not in {n for p in PROVIDERS for n in p.files}:
            raise StoreError("Unknown credential filename.")
        validate_value(name, value)
        if self.state(name) not in ("saved", "empty (kept)"):
            raise StoreError("Refusing to replace: the file is missing or protected.")
        temp = ".setup-" + secrets.token_hex(12)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.fd)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(value.encode("ascii") + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        except OSError:
            try:
                os.unlink(temp, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            raise
        os.fsync(self.fd)

    def save_secondary(self, provider, label, value):
        """Save an ADDITIONAL key as <provider>-<label>; the primary file is never
        touched. No-replace (os.link): replacing a secondary goes delete -> re-add."""
        if not re.fullmatch(r"[a-z0-9-]{1,40}", label):
            raise StoreError("Key label: 1-40 characters, lowercase letters, digits, dashes.")
        if provider not in {p.slug for p in PROVIDERS}:
            raise StoreError("Unknown provider.")
        name = f"{provider}-{label}"
        validate_value(name, value)
        if self.fd is None:
            try:
                self.path.mkdir(mode=0o700)
            except FileExistsError:
                pass
            self.__enter__()
        temp = ".setup-" + secrets.token_hex(12)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.fd)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(value.encode("ascii") + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            # Atomic publish without replacement, same as save_new.
            os.link(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd,
                    follow_symlinks=False)
        except FileExistsError:
            raise StoreError("A file already exists; it was kept.") from None
        finally:
            os.unlink(temp, dir_fd=self.fd)
        try:
            # Record ONLY after our own link succeeded, so a refused save never adopts a foreign file.
            # (A distrusted manifest reads as empty and is replaced: names it held become unmanaged, the safe side.)
            self._write_managed(self._managed() | {name})
        except OSError:
            raise StoreError("Saved, but the key could not be registered; it will not be listed or deletable here.") from None
        os.fsync(self.fd)

    def secondary_names(self, provider):
        """Existing `<provider>-<label>` files THIS wizard created, sorted. Foreign files that merely
        share the prefix (nvidia-2, cloudflare-workers-ai) and primary files never appear."""
        if provider not in {p.slug for p in PROVIDERS}:
            raise StoreError("Unknown provider.")
        if self.fd is None:
            return []
        prefix = provider + "-"
        present = set(os.listdir(self.fd))
        return sorted(n for n in self._managed() if n.startswith(prefix) and n in present)

def validate_value(name, value):
    if not value or len(value) > 8192 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise StoreError("Paste just the key: no spaces, newlines, or control characters.")
    if value.startswith(("export ", "Bearer ", "\"", "'")):
        raise StoreError("Paste the raw key without quotes or a command.")
    if name == "cloudflare-account-id" and not re.fullmatch(r"[a-fA-F0-9]{32}", value):
        raise StoreError("Account ID should contain 32 hexadecimal characters.")


def hidden_input(label):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise StoreError("Hidden input needs a terminal. Run csl setup-remote in Terminal.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(label)
        except getpass.GetPassWarning:
            raise StoreError("Hidden input is unavailable; nothing was saved.") from None


class TerminalInput:
    """Receive complete bracketed pastes without echo or a second Enter press."""

    def __enter__(self):
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise StoreError("Setup needs a terminal with hidden input.")
        self.fd = sys.stdin.fileno()
        self.original = termios.tcgetattr(self.fd)
        settings = termios.tcgetattr(self.fd)
        # ISIG off too: Ctrl-C then arrives as the byte read() turns into KeyboardInterrupt,
        # instead of a SIGINT that a process started with SIGINT IGNORED (any background job
        # of a non-interactive shell, e.g. a test gate run with `&`) silently drops -- cancel
        # did nothing there (found 2026-10-22). The original modes come back on exit.
        settings[3] &= ~(termios.ECHO | termios.ICANON | termios.ISIG)
        settings[6][termios.VMIN] = 1
        settings[6][termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSADRAIN, settings)
        self.last_paste = None
        sys.stderr.write("\x1b[?2004h")
        sys.stderr.flush()
        return self

    def __exit__(self, *args):
        try:
            # Queued duplicate pastes must never be delivered to the caller's shell.
            termios.tcflush(self.fd, termios.TCIFLUSH)
            sys.stderr.write("\x1b[?2004l")
            sys.stderr.flush()
        finally:
            self.last_paste = None
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.original)

    def byte(self):
        value = os.read(self.fd, 1)
        if not value or value == b"\x04":
            raise EOFError
        if value == b"\x03":
            raise KeyboardInterrupt
        return value

    def paste(self):
        value = bytearray()
        tail = bytearray()
        overflow = False
        while True:
            tail.extend(self.byte())
            if tail.endswith(b"\x1b[201~"):
                value.extend(tail[:-6])
                break
            if len(tail) > 6:
                if len(value) < 8192:
                    value.append(tail[0])
                else:
                    overflow = True
                del tail[0]
        if overflow:
            raise StoreError("Paste is too long; paste only the raw key.")
        try:
            return value.decode("ascii").rstrip("\r\n")
        except UnicodeDecodeError:
            raise StoreError("Paste only the raw API key (ASCII characters).") from None

    def read(self, label, secret=False):
        sys.stderr.write(label)
        sys.stderr.flush()
        value = bytearray()
        while True:
            char = self.byte()
            if char == b"\x1b":
                # CSI is used for both bracketed paste and arrow/navigation keys.
                if self.byte() != b"[":
                    continue
                sequence = bytearray()
                while len(sequence) < 32:
                    char = self.byte()
                    sequence.extend(char)
                    if 0x40 <= char[0] <= 0x7e:
                        break
                if sequence != b"200~":
                    continue
                try:
                    pasted = self.paste()
                except StoreError as exc:
                    sys.stderr.write(f"\n{exc}\n{label}")
                    sys.stderr.flush()
                    continue
                # A late second paste may reach a menu or the next field. Never echo it.
                if not secret or pasted == self.last_paste or value:
                    sys.stderr.write("\nPaste ignored here; use the requested field or menu choice.\n" + label)
                    sys.stderr.flush()
                    continue
                self.last_paste = pasted
                termios.tcflush(self.fd, termios.TCIFLUSH)
                sys.stderr.write("\n")
                sys.stderr.flush()
                return pasted
            if char in (b"\r", b"\n"):
                sys.stderr.write("\n")
                sys.stderr.flush()
                return value.decode("ascii")
            if char in (b"\x7f", b"\x08"):
                if value:
                    value.pop()
                    if not secret:
                        sys.stderr.write("\b \b")
                        sys.stderr.flush()
            elif 32 <= char[0] <= 126 and len(value) < 8192:
                value.extend(char)
                if not secret:
                    sys.stderr.write(char.decode("ascii"))
                    sys.stderr.flush()


def select(text, store):
    if text.lower() == "missing":
        # Optional trials, regional accounts and paid providers remain deliberate individual choices.
        return [p for p in PROVIDERS if not p.optional and not p.paid
                and any(store.state(n) == "missing" for n in p.files)]
    result = []
    for item in re.split(r"[,\s]+", text.strip().lower()):
        provider = next((p for i, p in enumerate(PROVIDERS, 1)
                         if item in (str(i), p.slug)), None)
        if provider is None:
            raise StoreError("Choose listed numbers or names, separated by commas, or 'missing'.")
        if provider not in result:
            result.append(provider)
    return result


def show(store):
    print(f"\nRemote API key setup\nSave to: {store.path}")
    print("Saved means stored, not tested. Account quotas and billing still apply.\n")
    for i, provider in enumerate(PROVIDERS, 1):
        if provider.optional and not PROVIDERS[i - 2].optional:
            print("\nOptional accounts (select individually):")
        note = f"{PAID_LABEL}; {provider.note}" if provider.paid else provider.note
        status = "sign-in row" if provider.auth == "login" else store.status(provider)
        print(f" {i:2}) {provider.name:23} {status:21} {note}")


def wizard(store, providers, terminal=None):
    added = []
    ask = terminal.read if terminal else input
    try:
        for i, provider in enumerate(providers, 1):
            print(f"\n[{i}/{len(providers)}] {provider.name}")
            if provider.auth == "login":
                # Plan A Task 4: a sign-in provider has no key files — run its login command
                # interactively (agy opens the browser itself); nothing is stored here.
                print(provider.url)
                print(provider.steps)
                argv = list(provider.login_cmd)
                # M2 review: the same agy the status checks — AGY_BIN when set (a set but
                # missing one is refused, never PATH's agy), else the bare name from PATH.
                override = os.environ.get("AGY_BIN") if provider.slug == "agy" else None
                if override:
                    if not os.path.isfile(os.path.expanduser(override)):
                        print(f"Not signing in: AGY_BIN={override!r} is not a file.")
                        continue
                    argv[0] = os.path.expanduser(override)
                else:
                    # which() returns executables only: WSL appends Windows PATH entries, and a
                    # non-executable `agy` there failed with "[Errno 13] Permission denied".
                    found = shutil.which(argv[0])
                    if not found:
                        print(_agy_install_hint(provider.url))
                        continue
                    argv[0] = found
                try:
                    subprocess.run(argv, check=False)
                except OSError as exc:
                    print(f"Could not run {' '.join(argv)}: {exc}")
                continue
            missing = [n for n in provider.files if store.state(n) == "missing"]
            if not missing:
                print("Existing files kept; nothing to add.")
                continue
            print(provider.url)
            print(provider.steps)
            action = ask("[o] Open page  [Enter] Paste key  [s] Skip  [q] Finish: ").strip().lower()
            while action not in ("", "o", "s", "q"):
                action = ask("Choose o, Enter, s, or q: ").strip().lower()
            if action == "q":
                return True
            if action == "s":
                continue
            if action == "o":
                opener = url_opener()
                try:
                    if opener is None:
                        raise OSError
                    subprocess.Popen(opener + [provider.url], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                except OSError:
                    print("Open the URL above in your browser.")
            # Gather this provider's missing fields before creating any files.
            pending = {}
            for name in missing:
                while True:
                    label = "Account ID" if name == "cloudflare-account-id" else "API key/token"
                    prompt = f"{label} (hidden; paste advances automatically; Enter skips provider): "
                    value = terminal.read(prompt, secret=True) if terminal else hidden_input(prompt)
                    if not value:
                        break
                    try:
                        validate_value(name, value)
                    except StoreError as exc:
                        print(exc)
                        continue
                    pending[name] = value
                    print("\033[32m✓ Key received\033[0m" if label == "API key/token"
                          else "\033[32m✓ Account ID received\033[0m", flush=True)
                    break
                if not value:
                    pending.clear()
                    break
            for name, value in pending.items():
                try:
                    store.save_new(name, value)
                    added.append(name)
                    print(f"Saved {name} (not tested).")
                except StoreError as exc:
                    print(f"{name}: {exc}")
                except OSError:
                    print(f"Could not finish saving {name}; check file status on the next run.")
            pending.clear()
    finally:
        print(f"\nSaved {len(added)} new file(s). Existing files kept. No API calls made.")
        if added:
            print("Added: " + ", ".join(added))
        print("Stored keys remain untested; session access depends on the provider and account.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Environment: LA_API_KEYS_DIR overrides ~/.api_keys; HOME supplies the default. "
        "LA_URL_OPENER overrides the browser opener (WSL: wslview, else explorer.exe). Keys are accepted only in hidden terminal prompts. "
        "Existing files are never overwritten. No validation or inference requests are made."))
    parser.add_argument("providers", nargs="*", help="optional provider names or numbers; otherwise show picker")
    parser.add_argument("--list", action="store_true", help="show providers and file status without changing anything")
    parser.add_argument("--recommended", action="store_true",
                        help="one pass over the recommended accounts (NVIDIA, Antigravity, Google Gemini), then exit")
    parser.add_argument("--keys-dir", type=Path, default=Path(os.environ.get("LA_API_KEYS_DIR", "~/.api_keys")),
                        help="credential directory (default: LA_API_KEYS_DIR or ~/.api_keys)")
    args = parser.parse_args(argv)
    try:
        with Store(args.keys_dir) as store:
            if args.recommended:
                if not sys.stdin.isatty() or not sys.stderr.isatty():
                    raise StoreError("Setup needs a terminal. Use --list for a read-only inventory.")
                print(f"\nRecommended free accounts: NVIDIA, Antigravity, Google Gemini\nSave to: {store.path}")
                print("Each can be skipped. Every other provider: csl setup-remote, any time later.")
                with TerminalInput() as terminal:
                    wizard(store, recommended_providers(), terminal)
                return 0
            show(store)
            if args.list:
                return 0
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                raise StoreError("Setup needs a terminal. Use --list for a read-only inventory.")
            with TerminalInput() as terminal:
                providers = select(",".join(args.providers), store) if args.providers else None
                while True:
                    if all(all(store.state(n) == "saved" for n in p.files) for p in PROVIDERS):
                        print("\n✓ All available providers have credentials saved. Setup complete.")
                        return 0
                    if providers is None:
                        print("\nSelect numbers/names, e.g. 5,6,8. 'missing' selects missing keys in the main group.")
                        answer = terminal.read("Providers [Enter to quit]: ").strip()
                        if not answer or answer.lower() == "q":
                            return 0
                        try:
                            providers = select(answer, store)
                        except StoreError as exc:
                            print(exc)
                            continue
                    if wizard(store, providers, terminal):
                        return 0
                    providers = None
                    show(store)
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\nSetup stopped. Previously saved files remain available.")
        return 130
    except StoreError as exc:
        print(f"Setup: {exc}", file=sys.stderr)
        return 1
    except OSError:
        print("Setup could not access the credential directory; check its location and permissions.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
