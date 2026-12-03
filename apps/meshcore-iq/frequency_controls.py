"""One accessible tuning strip; existing receiver backends own actual tuning."""
import math,re
import tkinter as tk
from tkinter import ttk

STEPS={'1 Hz':1,'10 Hz':10,'50 Hz':50,'100 Hz':100,'250 Hz':250,'500 Hz':500,
       '1 kHz':1000,'2,5 kHz':2500,'5 kHz':5000,'6,25 kHz':6250,'8,333 kHz':8333,
       '9 kHz':9000,'10 kHz':10000,'12,5 kHz':12500,'15 kHz':15000,'20 kHz':20000,
       '25 kHz':25000,'50 kHz':50000,'100 kHz':100000,'200 kHz':200000,
       '500 kHz':500000,'1 MHz':1000000,'5 MHz':5000000,'10 MHz':10000000}

MODE_STEPS={'AM':'1 kHz','USB':'250 Hz','LSB':'250 Hz','CW':'50 Hz','CW / Morse':'50 Hz',
            'NFM':'12,5 kHz','WFM':'100 kHz','FT8':'100 Hz','FT4':'100 Hz','RTTY':'100 Hz',
            'JS8':'100 Hz','WSPR':'10 Hz','PSK31':'10 Hz','Olivia':'100 Hz','MFSK16':'100 Hz'}

def stepped_frequency(hz, step, direction):
    if step == '8,333 kHz' and 118000000 <= hz < 137000000:
        spacing = 25000 / 3
        index = round((hz - 118000000) / spacing)
        return 118000000 + round((index + direction) * spacing)
    return hz + direction * STEPS[step]

def parse(value):
    match=re.fullmatch(r'\s*([+\-]?[\d.,]+)\s*(mhz|khz|hz)?\s*',str(value),re.I)
    if not match:raise ValueError('Wpisz np. 7,074 MHz, 7074 kHz albo 7074000 Hz.')
    number=float(match[1].replace(',','.'));unit=(match[2] or 'mhz').lower()
    # A pasted whole number of hertz remains convenient, without guessing kHz.
    if match[2] is None and number>=1000000 and number.is_integer():unit='hz'
    hz=number*{'hz':1,'khz':1000,'mhz':1000000}[unit]
    if not math.isfinite(hz) or not 1000<=hz<=2000000000:raise ValueError('Częstotliwość poza zakresem 0,001–2000 MHz.')
    return round(hz)

def band_for(hz):
    from hf_scan import RANGES
    # Prefer narrower overlapping receive ranges (e.g. 2 m over aircraft UHF).
    hits=[(high-low,name) for name,(low,high) in RANGES.items() if low<=hz<=high]
    return min(hits)[1] if hits else 'Poza zdefiniowanym pasmem'

# Left / Right arrows work like the − / + buttons anywhere in the window, except where
# they edit text. One handler per window; the first visible tuning strip receives it.
TEXT_CLASSES=('Entry','TEntry','Text','TCombobox','TSpinbox','Spinbox','Listbox')
_keyboard_bars={}

def _arrow(window,direction,event):
    try:
        focused=window.focus_get()
    except (KeyError,tk.TclError):focused=None
    if focused is not None and focused.winfo_class() in TEXT_CLASSES:return None
    for bar in list(_keyboard_bars.get(str(window),())):
        try:
            if bar.winfo_exists() and bar.winfo_viewable() and str(bar.down_button.cget('state'))!='disabled':
                bar.nudge(direction);return 'break'
        except tk.TclError:continue
    return None

def keyboard_tuning(bar):
    window=bar.winfo_toplevel();key=str(window)
    if key not in _keyboard_bars:
        _keyboard_bars[key]=[]
        window.bind('<Left>',lambda e:_arrow(window,-1,e),add='+')
        window.bind('<Right>',lambda e:_arrow(window,1,e),add='+')
    _keyboard_bars[key].append(bar)
    def forget(event):
        if event.widget is bar and bar in _keyboard_bars.get(key,[]):_keyboard_bars[key].remove(bar)
    bar.bind('<Destroy>',forget,add='+')

class Bar(ttk.Frame):
    def __init__(self,parent,getter,apply,status,variables=(),button='Ustaw',step=None,*,prominent=False,auto_step=None,jump_hint=False):
        super().__init__(parent,padding=(3,3))
        self.getter=getter;self.apply_frequency=apply;self.status=status;self.traces=[]
        self.auto_step=auto_step
        self.value=tk.StringVar(self);self.step=step if step is not None else tk.StringVar(self,value='Auto' if auto_step else '100 Hz');self.band=tk.StringVar(self)
        row=ttk.Frame(self);row.pack(fill='x')
        ttk.Label(row,text='MHz').pack(side='left')
        self.entry=ttk.Entry(row,textvariable=self.value,width=14,font=('Consolas',16 if prominent else 12,'bold'),
                             style='Dial.TEntry' if prominent else 'TEntry')
        self.entry.pack(side='left',padx=4)
        self.entry.bind('<Return>',self.commit)
        self.entry.bind('<Up>',lambda e:self.nudge(1));self.entry.bind('<Down>',lambda e:self.nudge(-1))
        self.entry.bind('<MouseWheel>',lambda e:self.nudge(1 if e.delta>0 else -1))
        self.entry.bind('<Button-4>',lambda e:self.nudge(1));self.entry.bind('<Button-5>',lambda e:self.nudge(-1))
        ttk.Button(row,text=button,command=self.commit,style='MainStart.TButton' if prominent else 'TButton').pack(side='left',padx=2)
        self.down_button=ttk.Button(row,text='−',width=3,command=lambda:self.nudge(-1));self.down_button.pack(side='left')
        self.up_button=ttk.Button(row,text='+',width=3,command=lambda:self.nudge(1));self.up_button.pack(side='left',padx=2)
        if jump_hint:
            ttk.Label(row,text='Np. 150 MHz + Enter').pack(side='left',padx=8)
        row=ttk.Frame(self);row.pack(fill='x',pady=(2,0))
        ttk.Label(row,text='Krok').pack(side='left',padx=(5,2))
        choices=('Auto',*STEPS) if auto_step else tuple(STEPS)
        ttk.Combobox(row,textvariable=self.step,values=choices,state='readonly',width=10).pack(side='left')
        if auto_step:
            self.step_hint=tk.StringVar(self)
            ttk.Label(row,textvariable=self.step_hint).pack(side='left',padx=(4,0))
            self.traces.append((self.step,self.step.trace_add('write',self.sync)))
        ttk.Label(row,textvariable=self.band).pack(side='left',padx=8)
        for variable in variables:self.traces.append((variable,variable.trace_add('write',self.sync)))
        self.bind('<Destroy>',self.destroyed,add='+');self.sync()
        keyboard_tuning(self)
    def sync(self,*args,force=False):
        try:hz=float(self.getter())
        except (ValueError,TypeError):return
        try:focused=self.focus_get()
        except (KeyError,tk.TclError):focused=None  # open combobox list has no widget object
        if force or focused is not self.entry:self.value.set(f'{hz/1e6:.6f}')
        self.band.set('Pasmo: '+band_for(hz))
        if self.auto_step:
            self.step_hint.set(f'({self.auto_step(hz)})' if self.step.get()=='Auto' else '')
    def commit(self,event=None):
        try:
            self.apply_hz(parse(self.value.get()))
        except (ValueError,OverflowError) as error:self.status(str(error))
        return 'break'
    def apply_hz(self,hz):
        try:
            hz=parse(f'{round(hz)} Hz')
            result=self.apply_frequency(hz)
            self.sync(force=True)
            return result
        except (ValueError,OverflowError) as error:
            self.status(str(error));self.sync(force=True);return False
    def nudge(self,direction):
        try:
            hz=float(self.getter())
            step=self.step.get()
            if step=='Auto' and self.auto_step:step=self.auto_step(hz)
            self.apply_hz(stepped_frequency(hz,step,direction))
        except (ValueError,KeyError) as error:self.status(str(error))
        return 'break'
    def destroyed(self,event):
        if event.widget is self:
            for variable,trace in self.traces:variable.trace_remove('write',trace)
            self.traces.clear()
    def attach(self,spectrum):
        """Ctrl+wheel tunes; a normal wheel keeps the established zoom gesture."""
        spectrum.frequency_bar=self
        spectrum.on_absolute_tune=self.apply_hz
        canvas=spectrum.canvas;tag='FrequencyTune'+str(id(self));self.drag=None
        spectrum.controls.zoom_info.set('Skala: przeciągnij · Ctrl+kółko: strojenie · kółko / Shift+przeciągnięcie: zoom')
        canvas.bindtags((tag,*canvas.bindtags()))
        def wheel(event):
            if not getattr(event,'state',0)&4:return
            return self.nudge(1 if getattr(event,'num',0)==4 or getattr(event,'delta',0)>0 else -1)
        def press(event):
            if getattr(event,'state',0)&1 or spectrum.controls.selecting:return
            canvas.focus_set()
            boxes=[canvas.bbox(item) for item in canvas.find_withtag('frequency-label')]
            if boxes and min(b[1] for b in boxes)<=event.y<=max(b[3] for b in boxes) and spectrum.plot_bounds:
                self.drag=(event.x,spectrum.plot_bounds,float(self.getter()))
                return 'break'
        def release(event):
            if self.drag is None:return
            x,bounds,frequency=self.drag;self.drag=None
            left,right,low,high=bounds
            if abs(event.x-x)<4:
                from spectrum_controls import frequency_at
                hz=frequency_at(event.x,*bounds)
                if hz is None:return 'break'
                center=getattr(spectrum,'display_center',None)
                if center is None:center=getattr(spectrum,'rf_center',None)
                if center is None and spectrum.latest is not None and len(spectrum.latest)==3:center=spectrum.latest[2]['frequency']
                if center is None and hasattr(spectrum,'nominal'):center=spectrum.nominal[0]
                if center is not None:self.apply_hz(center+hz)
                elif spectrum.on_tune:spectrum.on_tune(hz,None)
            else:self.apply_hz(frequency+(x-event.x)*(high-low)/(right-left))
            return 'break'
        for event,fn in [('<MouseWheel>',wheel),('<Button-4>',wheel),('<Button-5>',wheel),('<ButtonPress-1>',press),('<ButtonRelease-1>',release)]:canvas.bind_class(tag,event,fn)
