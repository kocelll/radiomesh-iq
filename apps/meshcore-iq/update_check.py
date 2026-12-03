"""Update notice (UX53-r39).

Asks GitHub once a day for the newest RadioMesh IQ release and, when it is newer
than this build, shows a small bar under the main navigation with a download
link. Nothing is downloaded or installed automatically. The check can be turned
off in "Więcej ▾" and only reads the public releases page of the project.
"""
import json
import os
import re
import threading
import time
import tkinter as tk
from tkinter import ttk

REVISION = 40                       # bump with every UX53 release
REPO = 'kocelll/radiomesh-iq'
API = f'https://api.github.com/repos/{REPO}/releases/latest'
PAGE = f'https://github.com/{REPO}/releases/latest'
DAY = 24 * 3600
FIRST_DELAY_MS = 15000              # after start-up, so the first seconds stay quiet

KEY_ON, KEY_TIME, KEY_LATEST, KEY_SKIP = 'update_check', 'update_checked', 'update_latest', 'update_skip'


def _path():
    import preferences
    return preferences.path()


def _load():
    try:
        data = json.loads(_path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(**values):
    try:
        target = _path()
        data = _load()
        data.update(values)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.update.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(target)
    except OSError:
        pass


def enabled():
    return _load().get(KEY_ON, True) is not False


def set_enabled(value):
    _save(**{KEY_ON: bool(value)})


def revision_of(text):
    """'ux53-r40', 'UX53-r40 — …', 'v46.1-ux53-r40-vdl2' → 40; anything else → None."""
    match = re.search(r'ux53-r(\d+)', str(text or ''), re.IGNORECASE)
    return int(match.group(1)) if match else None


def parse(release):
    """GitHub release JSON → {'rev', 'name', 'url'} or None."""
    if not isinstance(release, dict) or release.get('draft') or release.get('prerelease'):
        return None
    rev = revision_of(release.get('tag_name')) or revision_of(release.get('name'))
    if rev is None:
        return None
    url = release.get('html_url') or PAGE
    if not str(url).startswith('https://github.com/'):
        url = PAGE
    return {'rev': rev, 'name': f'UX53-r{rev}', 'url': url}


def fetch(timeout=8):
    url = os.environ.get('RADIOMESH_UPDATE_URL') or API
    from urllib.request import Request, urlopen
    request = Request(url, headers={'User-Agent': f'RadioMesh-IQ/UX53-r{REVISION}',
                                    'Accept': 'application/vnd.github+json'})
    with urlopen(request, timeout=timeout) as response:
        return parse(json.loads(response.read(200000).decode('utf-8')))


def pending():
    """Known newer release (from the last check) the user has not skipped."""
    data = _load()
    latest = data.get(KEY_LATEST)
    if not isinstance(latest, dict) or not isinstance(latest.get('rev'), int):
        return None
    if latest['rev'] <= REVISION or latest['rev'] == data.get(KEY_SKIP):
        return None
    return latest


class Banner(ttk.Frame):
    """Bar under the navigation. Shown only when there is something to say."""

    def __init__(self, master, after=None):
        super().__init__(master, padding=(2, 4))
        self.anchor = after
        self.release = None
        self.text = tk.StringVar()
        ttk.Label(self, textvariable=self.text).pack(side='left')
        self.later = ttk.Button(self, text='Później', command=self.hide)
        self.skip = ttk.Button(self, text='Pomiń tę wersję', command=self.skip_release)
        self.download = ttk.Button(self, text='Pobierz', style='Accent.TButton', command=self.open_page)
        self.later.pack(side='right')
        self.skip.pack(side='right', padx=6)
        self.download.pack(side='right')
        self.busy = False

    # --- showing -----------------------------------------------------------
    def _place(self):
        if not self.winfo_manager():
            options = dict(fill='x', pady=(6, 0))
            if self.anchor is not None and self.anchor.winfo_manager():
                options['after'] = self.anchor
            self.pack(**options)

    def offer(self, release):
        self.release = release
        self.text.set(f'Dostępna nowa wersja {release["name"]} (masz UX53-r{REVISION}).')
        self._buttons(True)
        self._place()

    def _buttons(self, full):
        for button in (self.later, self.skip, self.download):
            button.pack_forget()
        self.later.pack(side='right')
        if full:
            self.skip.pack(side='right', padx=6)
            self.download.pack(side='right')

    def note(self, message, seconds=6):
        """Short answer to a manual check ("masz najnowszą" / "brak połączenia")."""
        self.release = None
        self.text.set(message)
        self._buttons(False)
        self._place()
        self.after(seconds * 1000, lambda: self.release is None and self.hide())

    def hide(self):
        if self.winfo_manager():
            self.pack_forget()

    def open_page(self):
        if self.release:
            import webbrowser
            webbrowser.open(self.release['url'])

    def skip_release(self):
        if self.release:
            _save(**{KEY_SKIP: self.release['rev']})
        self.hide()

    # --- checking ----------------------------------------------------------
    def check(self, manual=False):
        if self.busy:
            return
        self.busy = True

        box = []

        def work():
            try:
                result, error = fetch(), None
            except Exception as exc:  # network, JSON, HTTP 404 before the first release…
                result, error = None, exc
            if error is None:
                values = {KEY_TIME: int(time.time())}
                if result:
                    values[KEY_LATEST] = result
                _save(**values)
            box.append((result, error))

        # Tk is touched only from the main thread: the worker fills `box`, the UI polls it.
        def poll():
            if box:
                self._done(*box[0], manual)
                return
            try:
                self.after(100, poll)
            except tk.TclError:
                self.busy = False

        threading.Thread(target=work, daemon=True).start()
        self.after(100, poll)

    def _done(self, result, error, manual):
        self.busy = False
        try:
            if error is not None:
                if manual:
                    self.note('Nie udało się sprawdzić aktualizacji (brak połączenia z GitHubem).')
                return
            if result and result['rev'] > REVISION and (manual or result['rev'] != _load().get(KEY_SKIP)):
                self.offer(result)
            elif manual:
                self.note(f'Masz najnowszą wersję (UX53-r{REVISION}).')
        except tk.TclError:
            pass


def install(master, after=None):
    """Create the bar, show a remembered newer release at once, check GitHub when due."""
    banner = Banner(master, after=after)
    known = pending()
    if known:
        banner.offer(known)

    def due():
        try:
            if enabled() and time.time() - float(_load().get(KEY_TIME) or 0) >= DAY:
                banner.check()
        except (tk.TclError, ValueError, TypeError):
            pass

    banner.after(FIRST_DELAY_MS, due)
    return banner
