"""Shared light teal desktop palette and Windows DPI setup."""
import sys
import hashlib, colorsys

BG='#eef4f5'
PANEL='#ffffff'
RAISED='#f4f8f9'
LINE='#d7e3e6'
TEXT='#203139'
MUTED='#52666d'
ACCENT='#087e8b'
SOFT='#e3f3f4'
DISABLED='#788c92'
LIGHT=dict(bg=BG,panel=PANEL,raised=RAISED,line=LINE,text=TEXT,muted=MUTED,accent=ACCENT,soft=SOFT,disabled=DISABLED)
DARK=dict(bg='#101a22',panel='#172630',raised='#1d303b',line='#3c5664',text='#edf5f7',muted='#b0c4ce',accent='#64d8df',soft='#254650',disabled='#889fa9')
# Home Pulse look: warm near-black, cream text, gold accent (alpha colours
# of the Lovelace card flattened onto its background, Tk has no alpha).
PULSE=dict(bg='#0f0d0b',panel='#17130f',raised='#1e1913',line='#2f2820',text='#eee6da',muted='#a39a8c',accent='#e3b56a',soft='#2a2218',disabled='#6d655a')
PULSE_STATUS=dict(ok='#7fd1a0',warn='#e9c46a',error='#f07a6a',idle='#6d655a',headline='#f1d39c')
# Transceiver look (UX53-r28): night-blue panels, amber dial like a radio front panel.
XCVR=dict(bg='#0d1424',panel='#121c31',raised='#18243d',line='#2b3a5a',text='#dde6f3',muted='#9aa9c2',accent='#f0b53a',soft='#1d2c4a',disabled='#5f6f8c')
XCVR_STATUS=dict(ok='#7fd1a0',warn='#f0b53a',error='#ff7b7b',idle='#5f6f8c',headline='#f0b53a')
MODES=('Jasny','Ciemny','Pulse','Transceiver','Systemowy')
_dark=False
_pulse=False
_xcvr=False
_sender_pairs={}


def palette():return PULSE if _pulse else XCVR if _xcvr else DARK if _dark else LIGHT


def is_pulse():return _pulse


def is_transceiver():return _xcvr


def headline_font():
    """Serif headline in the Pulse look, bold sans elsewhere."""
    return ('Georgia',18) if _pulse else ('Segoe UI',15,'bold')


def status_colors():
    """LED / headline colours for the current look."""
    if _pulse:return PULSE_STATUS
    if _xcvr:return XCVR_STATUS
    if _dark:return dict(ok='#7fd1a0',warn='#e9c46a',error='#ff7b7b',idle='#889fa9',headline='#edf5f7')
    return dict(ok='#1f9d55',warn='#b7791f',error='#c53030',idle='#788c92',headline='#203139')


LIGHT_SCOPE=dict(plot=SOFT, grid='#b6d5d8', label='#30565d', trace=ACCENT,
                 waterfall='#edf8f8', divider='#82afb3', handle=ACCENT, time=MUTED,
                 passband='#13858e', tune='#a93b36', tone='#805400', fill='#d4ecec')
DARK_SCOPE=dict(plot='#071426', grid='#244057', label='#bed2e4', trace='#65e0c1',
                waterfall='#071426', divider='#39546a', handle='#8badbf', time='#a9c2d5',
                passband='#64d8df', tune='#ff6262', tone='#ffe07b', fill='#123a44')


PULSE_SCOPE=dict(plot='#15110d', grid='#463b2e', label='#ddd2c2', trace='#ffd27a',
                 waterfall='#0b0907', divider='#3d342a', handle='#c9a46a', time='#9a9184',
                 passband='#7fd1a0', tune='#f07a6a', tone='#e9c46a', fill='#3d2e17')


XCVR_SCOPE=dict(plot='#0b1530', grid='#1d2f52', label='#9fb1cf', trace='#5ab8ff',
                waterfall='#06102a', divider='#2b3a5a', handle='#f0b53a', time='#9aa9c2',
                passband='#f0b53a', tune='#ff6262', tone='#ffe07b', fill='#123058')


def scope_palette():
    return PULSE_SCOPE if _pulse else XCVR_SCOPE if _xcvr else DARK_SCOPE if _dark else LIGHT_SCOPE


def sender_color(identity, dark=None):
    if dark is None:dark=_dark
    hue=int.from_bytes(hashlib.sha256(str(identity).encode('utf-8')).digest()[:4],'big')/2**32
    if dark:
        rgb=colorsys.hsv_to_rgb(hue,.27,1)
    else:
        # Maintain distinct hues and readable names on white / alternate rows.
        value=.68
        while True:
            rgb=colorsys.hsv_to_rgb(hue,.8,value)
            linear=[c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4 for c in rgb]
            luminance=sum(c*w for c,w in zip(linear,(.2126,.7152,.0722)))
            if luminance<=.15 or value<=.3:break
            value-=.02
    color='#'+''.join(f'{round(c*255):02x}' for c in rgb)
    _sender_pairs[color]=(str(identity),dark)
    return color


def enable_dpi():
    if sys.platform!='win32':return
    try:
        import ctypes
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError,OSError):pass


def apply(root,mode=None):
    global _dark,_pulse,_xcvr
    import tkinter as tk
    controller=getattr(root,'_radiomesh_theme',None)
    if controller is None:
        controller=Controller(root,mode);root._radiomesh_theme=controller
    elif mode is not None:controller.mode.set(mode if mode in MODES else 'Jasny')
    _pulse=controller.mode.get()=='Pulse'
    _xcvr=controller.mode.get()=='Transceiver'
    _dark=controller.effective_dark()
    colors=palette()
    BG,PANEL,RAISED,LINE,TEXT,MUTED,ACCENT,SOFT,DISABLED=(colors[k] for k in ('bg','panel','raised','line','text','muted','accent','soft','disabled'))
    from tkinter import ttk
    style=ttk.Style(root)
    if style.theme_use()!='clam':style.theme_use('clam')
    scale=max(1.,float(root.tk.call('tk','scaling'))*72/96)
    root.configure(background=BG);root.option_add('*Font',('Segoe UI',9))
    root.option_add('*Toplevel.background',BG)
    style.configure('.',font=('Segoe UI',9),background=BG,foreground=TEXT,bordercolor=LINE,lightcolor=LINE,darkcolor=LINE)
    status=status_colors()
    serif=headline_font()
    style.configure('Title.TLabel',font=('Segoe UI',14,'bold'),foreground=TEXT)
    # Header: small spaced caps above a plain-language state line.
    style.configure('Eyebrow.TLabel',font=('Segoe UI',8,'bold'),foreground=ACCENT)
    style.configure('Headline.TLabel',font=serif,foreground=status['headline'])
    style.configure('Pill.TLabel',font=('Segoe UI',9),background=RAISED,foreground=TEXT,padding=(10,3),
                    relief='solid',borderwidth=1,bordercolor=LINE,lightcolor=LINE,darkcolor=LINE)
    for name,key in (('PillOk','ok'),('PillWarn','warn'),('PillError','error')):
        style.configure(f'{name}.TLabel',font=('Segoe UI',9),background=RAISED,foreground=TEXT,padding=(10,3),
                        relief='solid',borderwidth=1,bordercolor=status[key],lightcolor=status[key],darkcolor=status[key])
    highlight='#2a231b' if _pulse else '#2e4754' if _dark else '#ffffff'
    shadow='#080605' if _pulse else '#0d171d' if _dark else '#c6d3d7'
    instrument='#14110d' if _pulse else '#121e26' if _dark else SOFT
    style.configure('TButton',padding=(8,4),font=('Segoe UI',9),background=PANEL,bordercolor=LINE,
                    lightcolor=highlight,darkcolor=shadow,relief='raised',borderwidth=1)
    style.map('TButton',background=[('disabled',RAISED),('pressed',LINE),('active',SOFT)],
              foreground=[('disabled',DISABLED)],relief=[('pressed','sunken'),('disabled','flat')],
              bordercolor=[('focus',ACCENT)])
    style.configure('TEntry',fieldbackground=PANEL,foreground=TEXT,insertcolor=TEXT,bordercolor=LINE,
                    lightcolor=shadow,darkcolor=highlight,padding=4)
    style.map('TEntry',bordercolor=[('focus',ACCENT)])
    style.configure('Dial.TEntry',fieldbackground=instrument,foreground=TEXT,insertcolor=ACCENT,
                    bordercolor=ACCENT,lightcolor=shadow,darkcolor=highlight)
    style.configure('TCombobox',fieldbackground=PANEL,background=RAISED,foreground=TEXT,arrowcolor=MUTED,bordercolor=LINE,padding=4)
    style.map('TCombobox',fieldbackground=[('disabled',BG),('readonly',PANEL)],foreground=[('disabled',DISABLED),('readonly',TEXT)],selectbackground=[('readonly',SOFT)],selectforeground=[('readonly',TEXT)],bordercolor=[('focus',ACCENT)])
    style.configure('TNotebook',background=BG,borderwidth=0)
    style.configure('TNotebook.Tab',background=RAISED,padding=(12,5),borderwidth=0)
    style.map('TNotebook.Tab',background=[('selected',SOFT)],foreground=[('selected',ACCENT)])
    style.configure('Accent.TButton',background=ACCENT,foreground='#ffffff')
    style.map('Accent.TButton',background=[('disabled',RAISED),('active','#066875')],foreground=[('disabled',DISABLED)])
    style.configure('TCheckbutton',indicatorbackground=PANEL,indicatorforeground=ACCENT)
    style.map('TCheckbutton',indicatorbackground=[('selected',ACCENT)],foreground=[('disabled',DISABLED)])
    style.configure('Treeview',background=PANEL,fieldbackground=PANEL,foreground=TEXT,rowheight=round(26*scale),font=('Segoe UI',9),borderwidth=0)
    style.configure('Treeview.Heading',background=RAISED,foreground=MUTED,font=('Segoe UI',9,'bold'),padding=(8,5),relief='flat')
    style.map('Treeview',background=[('selected',SOFT)],foreground=[('selected',TEXT)])
    style.configure('Mesh.Treeview.Heading',background='#2a2218' if _pulse else '#254650' if _dark else '#d8efee',
                    foreground=TEXT,padding=(8,6))
    style.map('Mesh.Treeview.Heading',background=[('active',SOFT)])
    style.map('Mesh.Treeview',background=[('selected','#3a2f21' if _pulse else '#315461' if _dark else '#c6ece9')],
              foreground=[('selected',TEXT)])
    root.option_add('*Text.background',PANEL);root.option_add('*Text.foreground',TEXT);root.option_add('*Text.insertBackground',ACCENT)
    root.option_add('*Text.selectBackground',SOFT);root.option_add('*Text.selectForeground',TEXT)
    root.option_add('*TCombobox*Listbox.background',PANEL);root.option_add('*TCombobox*Listbox.foreground',TEXT)
    root.option_add('*TCombobox*Listbox.selectBackground',SOFT);root.option_add('*TCombobox*Listbox.selectForeground',TEXT)
    style.configure('TFrame',background=BG)
    style.configure('Instrument.TFrame',background=instrument,relief='solid',borderwidth=1,
                    bordercolor=LINE,lightcolor=highlight,darkcolor=shadow)
    style.configure('Instrument.TLabel',background=instrument,foreground=TEXT)
    style.configure('InstrumentHeading.TLabel',background=instrument,foreground=TEXT,font=('Segoe UI',9,'bold'))
    style.configure('InstrumentDetail.TLabel',background=instrument,foreground=MUTED,font=('Segoe UI',8))
    style.configure('TLabelframe',background=BG,bordercolor=LINE)
    style.configure('TLabelframe.Label',background=BG,foreground=TEXT)
    style.configure('TLabel',background=BG,foreground=TEXT)
    style.configure('Panel.TLabel',background=PANEL,foreground=TEXT)
    style.configure('Readout.TLabel',background=BG,foreground=ACCENT,font=('Consolas',18,'bold'),padding=0,relief='flat',borderwidth=0)
    style.configure('Clock.TLabel',background=BG,foreground=MUTED,font=('Consolas',11),padding=(6,1),relief='flat',borderwidth=0)
    style.configure('MainDial.TLabel',background=BG,foreground=ACCENT,padding=0,relief='flat',borderwidth=0)
    style.configure('MainMuted.TLabel',foreground=MUTED)
    style.configure('MapBar.TFrame',background=SOFT)
    style.configure('MapBar.TLabel',background=SOFT,foreground=TEXT)
    # Selected choice on the map bar: accent colours, same size as MapBar buttons.
    style.configure('MapBarActive.TButton',background=ACCENT,foreground='#102127' if _dark else '#ffffff',padding=(5,4))
    style.map('MapBarActive.TButton',background=[('active','#8adcd6' if _dark else '#066875')])
    # Clickable menu labels (DSP ▾) while something in them is switched on (UX53-r36).
    style.configure('Open.TLabel',background=ACCENT,foreground='#1b140b' if _pulse else '#2a1c00' if _xcvr else '#102127' if _dark else '#ffffff')
    style.configure('MapBar.TButton',background=SOFT,foreground=TEXT,padding=(5,4))
    style.map('MapBar.TButton',background=[('disabled',SOFT),('active',LINE)],foreground=[('disabled',DISABLED)])
    start_text='#1b140b' if _pulse else '#133d41' if _dark else '#ffffff'
    # Start buttons (UX53-r37): plain while idle; lit while receiving (then disabled, Stop is the action).
    style.configure('Start.TButton',font=('Segoe UI',9,'bold'))
    style.map('Start.TButton',background=[('disabled',ACCENT)],foreground=[('disabled',start_text)],
              bordercolor=[('disabled',ACCENT)])
    style.configure('MainStart.TButton',background=ACCENT,foreground=start_text,
                    bordercolor=ACCENT,font=('Segoe UI',9,'bold'))
    style.map('MainStart.TButton',background=[('disabled',RAISED),('active','#f1d39c' if _pulse else '#8adcd6' if _dark else '#066875')],
              foreground=[('disabled',DISABLED),('!disabled',start_text)],
              bordercolor=[('disabled',LINE),('!disabled',ACCENT)])
    style.configure('TScale',background=BG,troughcolor=LINE)
    style.configure('Sash',sashthickness=9,gripcount=10)
    style.configure('TScrollbar',background=RAISED,troughcolor=BG,arrowcolor=TEXT)
    style.configure('TProgressbar',background=ACCENT,troughcolor=RAISED)
    if _pulse:
        style.configure('Accent.TButton',foreground='#1b140b')
        style.map('Accent.TButton',background=[('disabled',RAISED),('active','#f1d39c')],foreground=[('disabled',DISABLED),('!disabled','#1b140b')])
        # Flat, quiet controls: thin warm outlines instead of bevels.
        outline='#43392d'
        style.configure('TButton',relief='solid',borderwidth=1,lightcolor=outline,darkcolor=outline,bordercolor=outline,padding=(10,5))
        style.map('TButton',bordercolor=[('focus',ACCENT),('active',ACCENT)],lightcolor=[('active',ACCENT)],darkcolor=[('active',ACCENT)],
                  background=[('disabled',BG),('pressed',SOFT),('active',RAISED)],relief=[('pressed','solid'),('disabled','solid')])
        style.configure('TNotebook.Tab',background=BG,foreground=MUTED,padding=(14,6))
        style.map('TNotebook.Tab',background=[('selected',RAISED)],foreground=[('selected',ACCENT)])
        style.configure('TLabelframe.Label',background=BG,foreground=ACCENT,font=('Segoe UI',8,'bold'))
    elif _xcvr:
        dark_text='#2a1c00'
        style.configure('Accent.TButton',foreground=dark_text)
        style.map('Accent.TButton',background=[('disabled',RAISED),('active','#f7cf6e')],foreground=[('disabled',DISABLED),('!disabled',dark_text)])
        style.configure('MainStart.TButton',foreground=dark_text)
        style.map('Start.TButton',background=[('disabled',ACCENT)],foreground=[('disabled',dark_text)],bordercolor=[('disabled',ACCENT)])
        style.map('MainStart.TButton',background=[('disabled',RAISED),('active','#f7cf6e')],
                  foreground=[('disabled',DISABLED),('!disabled',dark_text)],bordercolor=[('disabled',LINE),('!disabled',ACCENT)])
        style.configure('MapBarActive.TButton',foreground=dark_text)
        style.map('MapBarActive.TButton',background=[('active','#f7cf6e')])
        # Front-panel dial: amber window with dark digits; clock in the same style.
        style.configure('Readout.TLabel',background=ACCENT,foreground=dark_text,font=('Consolas',24,'bold'),
                        padding=(14,1),relief='solid',borderwidth=2,bordercolor='#7a5207')
        style.configure('MainDial.TLabel',background=ACCENT,foreground=dark_text,padding=(12,0),relief='solid',borderwidth=2,bordercolor='#7a5207')
        style.configure('Clock.TLabel',background='#2a2410',foreground=ACCENT,font=('Consolas',13,'bold'),
                        padding=(10,2),relief='solid',borderwidth=1,bordercolor='#7a5207')
        style.configure('TNotebook.Tab',background=RAISED,foreground=MUTED,padding=(12,5))
        style.map('TNotebook.Tab',background=[('selected',SOFT)],foreground=[('selected',ACCENT)])
    elif _dark:
        style.configure('Accent.TButton',foreground='#102127')
        style.map('Accent.TButton',background=[('disabled',RAISED),('active','#8ee9ed')],foreground=[('disabled',DISABLED),('!disabled','#102127')])
    root.option_add('*Menu.background',PANEL);root.option_add('*Menu.foreground',TEXT)
    controller.paint(root)
    if not controller.started:controller.start()
    return style


def system_dark():
    """Read OS appearance without changing any system setting."""
    try:
        if sys.platform=='win32':
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
                return winreg.QueryValueEx(key,'AppsUseLightTheme')[0]==0
        import subprocess
        command=['defaults','read','-g','AppleInterfaceStyle'] if sys.platform=='darwin' else ['gsettings','get','org.gnome.desktop.interface','color-scheme']
        result=subprocess.run(command,capture_output=True,text=True,timeout=1)
        return result.returncode==0 and 'dark' in result.stdout.lower()
    except (OSError,ValueError,TimeoutError):return False
    except Exception:return False


class Controller:
    def __init__(self,root,mode=None):
        import json,tkinter as tk
        from preferences import path
        try:saved=json.loads(path().read_text(encoding='utf-8')).get('appearance','Jasny')
        except (OSError,ValueError,AttributeError):saved='Jasny'
        choice=mode if mode in MODES else saved
        self.root=root;self.mode=tk.StringVar(root,value=choice if choice in MODES else 'Jasny')
        self.started=False;self.timer=None;self.previous=None;self.error=''
    def effective_dark(self):return system_dark() if self.mode.get()=='Systemowy' else self.mode.get() in ('Ciemny','Pulse','Transceiver')
    def start(self):
        from action_cursor import install
        install(self.root)
        self.started=True;self.previous=_dark
        self.mode.trace_add('write',self.changed)
        self.root.bind_all('<Map>',self.mapped,add='+')
        self.root.bind('<Destroy>',self.destroyed,add='+')
        self.timer=self.root.after(2500,self.poll)
    def changed(self,*args):
        import json
        from preferences import path
        if self.mode.get() not in MODES:self.mode.set('Jasny');return
        apply(self.root);self.previous=_dark
        try:
            target=path();target.parent.mkdir(parents=True,exist_ok=True)
            try:data=json.loads(target.read_text(encoding='utf-8'))
            except (OSError,ValueError):data={}
            if not isinstance(data,dict):data={}
            data['appearance']=self.mode.get();temporary=target.with_suffix('.theme.tmp')
            temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target);self.error=''
        except OSError:self.error='Nie udało się zapisać wyglądu.'
        self.root.event_generate('<<RadioMeshThemeChanged>>',when='tail')
    def mapped(self,event):
        import tkinter as tk
        from tkinter import ttk
        if event.widget==self.root or isinstance(event.widget,(tk.Toplevel,tk.Text,tk.Button,tk.Canvas,tk.Listbox,tk.Menu,ttk.Treeview)):self.paint(event.widget)
    def paint(self,widget):
        import tkinter as tk
        from tkinter import ttk
        c=palette()
        swaps={}
        for role in LIGHT:
            swaps[LIGHT[role]]=c[role];swaps[DARK[role]]=c[role];swaps[PULSE[role]]=c[role];swaps[XCVR[role]]=c[role]
        for scope in (LIGHT_SCOPE,DARK_SCOPE,PULSE_SCOPE,XCVR_SCOPE):
            for role,value in scope.items():swaps.setdefault(value,scope_palette()[role])
        def color(value):
            value=str(value).lower()
            if value in _sender_pairs:return sender_color(_sender_pairs[value][0])
            return swaps.get(value,value)
        try:
            if widget==self.root or isinstance(widget,tk.Toplevel):widget.configure(background=c['bg'])
            elif isinstance(widget,tk.Text):
                widget.configure(background=c['panel'],foreground=c['text'],insertbackground=c['accent'],selectbackground=c['soft'],selectforeground=c['text'])
                for tag in widget.tag_names():
                    for option in ('foreground','background'):
                        old=widget.tag_cget(tag,option)
                        if old:widget.tag_configure(tag,**{option:color(old)})
            elif isinstance(widget,ttk.Treeview):
                for tag in widget.tk.splitlist(widget.tk.call(widget._w,'tag','names')):
                    for option in ('foreground','background'):
                        old=widget.tag_configure(tag).get(option)
                        if old:widget.tag_configure(tag,**{option:color(old)})
                    if tag=='emergency':widget.tag_configure(tag,background='#5a222c' if _dark else '#fee2e2',foreground='#ffdce1' if _dark else '#991b1b')
                    if tag=='old_emergency':widget.tag_configure(tag,background=c['raised'],foreground=c['muted'])
            elif isinstance(widget,(tk.Canvas,tk.Button,tk.Listbox,tk.Menu)):
                for option in ('background','foreground','activebackground','activeforeground','selectbackground','selectforeground'):
                    try:widget.configure(**{option:color(widget.cget(option))})
                    except tk.TclError:pass
                # Repaint custom interface surfaces, leaving geographic tiles intact.
                if isinstance(widget,tk.Canvas) and getattr(widget,'_radiomesh_surface',False):
                    for item in widget.find_all():
                        for option in ('fill','outline'):
                            try:
                                old=widget.itemcget(item,option)
                                if old:widget.itemconfigure(item,**{option:color(old)})
                            except tk.TclError:pass
            if isinstance(widget,ttk.Label) and widget.cget('foreground') in ('#087e8b','#64d8df','#e3b56a','#f0b53a'):widget.configure(foreground=c['accent'])
            for child in widget.winfo_children():self.paint(child)
        except tk.TclError:pass
    def poll(self):
        self.timer=None
        if self.mode.get()=='Systemowy' and self.effective_dark()!=self.previous:apply(self.root);self.previous=_dark
        self.timer=self.root.after(2500,self.poll)
    def destroyed(self,event):
        if event.widget==self.root and self.timer:
            try:self.root.after_cancel(self.timer)
            except Exception:pass
            self.timer=None


def selector(parent):
    """A shared variable updates every open module, and is saved immediately."""
    from tkinter import ttk
    root=parent._root()
    if not hasattr(root,'_radiomesh_theme'):apply(root)
    box=ttk.Combobox(parent,textvariable=root._radiomesh_theme.mode,values=MODES,state='readonly',width=11)
    box.pack(side='right',padx=6)
    return box


try:   # UX53-r36: buttons that unfold something are highlighted while it is open
    import open_state
    open_state.install()
except ImportError:
    pass
