"""Diagnostic views built from local reception and decoder events."""
from collections import Counter
from statistics import median
import math
import re
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.font import Font

from chat import identity
from ui_theme import LIGHT, palette


SERIES = (
    ('energy', 'Aktywność RF', '#edaa42'),
    ('burst', 'Fragmenty', '#42c7c1'),
    ('crc', 'Poprawny CRC (C++)', '#59cb78'),
    ('frames', 'Ramki w tabeli', '#6da9ff'),
    ('messages', 'Nowe wiadomości', '#d890ef'),
    ('queue', 'Kolejka (maks.)', '#fc887d'),
)
STEP = 5
WINDOW = 60
LIGHT_SERIES = ('#a66a09', '#087e8b', '#287640', '#285fb0', '#8b429d', '#b2483e')


def clock_label(stamp):
    return time.strftime('%H:%M:%S', time.localtime(stamp))


def frequency_offsets(records):
    groups = {}
    for record in records:
        value = record.get('cfo_hz')
        stamp = record.get('received_at')
        if record.get('proto') not in ('meshcore','meshtastic'):
            continue
        if not (record.get('phy_crc_ok') is True or record.get('confidence') == 'verified'):
            continue
        if type(value) not in (int,float) or not math.isfinite(value) or not stamp:
            continue
        tuning = record.get('receiver_tuning_hz')
        key = (record['proto'], record.get('scan_profile') or (f'{tuning / 1e6:.6f} MHz' if tuning else None),
               record.get('sf'), record.get('bw'))
        groups.setdefault(key, []).append((stamp, value, record.get('from') or '—'))
    lines = ['CFO w Hz · odbiór lokalny · wyniki pogrupowane według profilu.',
             'Na pomiar wpływa częstotliwość nadajnika i odbiornika.']
    if not groups:
        lines.append('Brak oszacowań CFO z poprawnie odebranych ramek.')
    for (protocol, profile, sf, bw), samples in groups.items():
        samples.sort()
        lines.append(f'\n{protocol} · {profile or "—"} · SF{sf} / BW {bw} Hz · '
                     f'{len(samples)} pomiarów · mediana {median(s[1] for s in samples):+.1f} Hz')
        lines.extend(f'{clock_label(stamp)} · {value:+.1f} Hz · {sender}'
                     for stamp,value,sender in samples[-100:])
    return '\n'.join(lines)


def number_results(records, start, end, sender, channel, prefix, count, *, snr=None):
    pattern = re.compile(re.escape(prefix) + r'\s+([0-9]{1,6})')
    matches = (
        (int(match[1]), record.get('snr'))
        for record in records
        if record.get('proto') in ('meshcore', 'meshtastic')
        and record.get('decrypted') is not False
        and start <= record.get('received_at', 0) <= end
        and str(record.get('from') or '').casefold() == sender.casefold()
        and str(record.get('mc_channel') or '').casefold() == channel.casefold()
        and (match := pattern.fullmatch(str(record.get('text') or '').strip()))
        and 1 <= int(match[1]) <= count
    )
    found = Counter()
    for number, value in matches:
        found[number] += 1
        if snr is not None and number not in snr and type(value) in (int, float) and math.isfinite(value):
            snr[number] = value
    return found


def numbered_test(parent, records, receiver_counters=None):
    window = tk.Toplevel(parent)
    window.title('Pomiar numerowany · porównanie anten A/B')
    form = ttk.Frame(window, padding=10)
    form.pack(fill='both', expand=True)
    fields = {}
    inputs = []
    for row, (key, title, default) in enumerate((
        ('sender', 'Identyfikator nadawcy (pole from w RAW)', ''),
        ('channel', 'Kanał (jak w tabeli)', ''),
        ('prefix', 'Prefiks wiadomości', 'TEST'),
        ('count', 'Liczba wysłanych wiadomości', '20'),
    )):
        ttk.Label(form, text=title).grid(row=row, column=0, sticky='w', padx=4, pady=3)
        fields[key] = tk.StringVar(value=default)
        entry = ttk.Entry(form, textvariable=fields[key], width=28)
        entry.grid(row=row, column=1, sticky='ew', padx=4)
        inputs.append(entry)
    ttk.Label(form, text='Wyślij serię TEST-A 1 … TEST-A 20, zmień antenę i wyślij TEST-B 1 … TEST-B 20.\n'
                        'Użyj tych samych ustawień odbiornika. TEST to prefiks, który możesz zmienić.').grid(
                            row=4, columnspan=2, sticky='w', pady=4)
    result = tk.StringVar()
    measurement = None
    end = None
    trials = []

    def refresh():
        current = trials + ([measurement] if measurement is not None and end is None else [])
        for index, (label, start, stop, sender, channel, prefix, count, before, after) in enumerate(current):
            snr = {}
            found = number_results(records(), start, time.time() if stop is None else stop,
                                   sender, channel, prefix, count, snr=snr)
            missing = [str(number) for number in range(1, count + 1) if number not in found]
            duplicates = [f'{number} ({copies}×)' for number, copies in sorted(found.items()) if copies > 1]
            signal = f'{median(snr.values()):+.1f} dB ({len(snr)} numerów)' if snr else 'brak danych'
            lines = [f'Antena {label} · {prefix} · {clock_label(start)}–{clock_label(stop or time.time())}',
                     f'Odebrane numery: {len(found)}/{count} · kopie: {sum(found.values())-len(found)}',
                     f'Mediana SNR: {signal}', f"Brak w nasłuchu: {', '.join(missing) or '—'}",
                     f"Powtórzone numery: {', '.join(duplicates) or '—'}"]
            counters = after if stop is not None else (receiver_counters() if receiver_counters else {})
            for key, value in counters.items():
                if key in before:
                    change = value-before[key]
                    lines.append(f'{key}: {change if change >= 0 else "licznik zresetowany"}')
            results[index].set('\n'.join(lines))

    def save():
        refresh()
        path = filedialog.asksaveasfilename(parent=window, defaultextension='.txt',
                                           initialfile='RadioMesh-test-anten-AB.txt',
                                           filetypes=[('Raport tekstowy', '*.txt')])
        if path:
            sender, channel = trials[0][3:5]
            report = f'RadioMesh IQ · test anten A/B\nNadawca: {sender} · kanał: {channel}\n\n'
            try:
                Path(path).write_text(report+'\n\n'.join(v.get() for v in results)+'\n', encoding='utf-8')
            except OSError as error:
                messagebox.showerror('Zapis raportu', str(error), parent=window)

    def toggle():
        nonlocal measurement, end
        if measurement is not None and end is None:
            end = time.time()
            trials.append((*measurement[:2], end, *measurement[3:-1],
                           receiver_counters() if receiver_counters else {}))
            start_button.configure(text='Rozpocznij próbę B' if len(trials) == 1 else 'Nowe porównanie')
            if len(trials) == 2:
                for entry in inputs:
                    entry.state(['!disabled'])
                save_button.state(['!disabled'])
            refresh()
            return
        sender, channel, prefix, count = (fields[key].get().strip() for key in ('sender','channel','prefix','count'))
        if not sender or not channel or not prefix or not re.fullmatch(r'[0-9]{1,3}', count) or not 1 <= int(count) <= 500:
            result.set('Wpisz nadawcę, kanał, prefiks i liczbę od 1 do 500.')
            return
        result.set('')
        if len(trials) == 2:
            trials.clear()
            for value in results:
                value.set('')
            save_button.state(['disabled'])
        label = 'B' if trials else 'A'
        measurement = (label, time.time(), None, sender, channel, f'{prefix}-{label}', int(count),
                       receiver_counters() if receiver_counters else {}, None)
        end = None
        for entry in inputs:
            entry.state(['disabled'])
        start_button.configure(text='Zakończ pomiar')
        refresh()

    start_button = ttk.Button(form, text='Rozpocznij próbę A', command=toggle)
    start_button.grid(row=5, column=0, sticky='w', pady=4)
    ttk.Button(form, text='Odśwież wynik', command=refresh).grid(row=5, column=1, sticky='w')
    results = [tk.StringVar(), tk.StringVar()]
    for column, value in enumerate(results):
        ttk.Label(form, textvariable=value, wraplength=300, justify='left').grid(row=6,column=column,sticky='nw',padx=4,pady=8)
    ttk.Label(form,textvariable=result,wraplength=600).grid(row=7,columnspan=2,sticky='w')
    save_button = ttk.Button(form,text='Zapisz porównanie TXT',command=save,state='disabled')
    save_button.grid(row=8,column=0,sticky='w',pady=4)


class Disclosure(ttk.Frame):
    def __init__(self,parent,label,on_toggle=None):
        super().__init__(parent)
        self.label=label
        self.on_toggle=on_toggle
        self.button=ttk.Button(self,text=f'{label} ▾',command=self.toggle,style='MapBar.TButton')
        self.button.pack(anchor='w')
        self.body=ttk.Frame(self)

    def toggle(self):
        if self.body.winfo_manager():
            self.body.pack_forget()
            self.button.configure(text=f'{self.label} ▾')
        else:
            self.body.pack(fill='both',expand=True,pady=(4,0))
            self.button.configure(text=f'{self.label} ▴')
        if self.on_toggle:self.on_toggle()


class ReceptionChart(tk.Canvas):
    """Compare records and their conversation entries on one count scale."""
    def __init__(self,parent):
        super().__init__(parent,height=155,highlightthickness=0)
        self.values=()
        self.chart_palette=None
        self.bind('<Configure>',lambda event:self.draw())
        self.font=Font(root=self,family='Segoe UI',size=9)

    def update_counts(self,counts):
        values=tuple((counts[key],counts[key+'_text']) for key in ('meshcore','meshtastic'))
        if values!=self.values or self.chart_palette is not palette():
            self.values=values
            self.draw()

    def draw(self):
        colors=palette()
        self.chart_palette=colors
        self.configure(background=colors['panel'])
        self.delete('all')
        self.create_text(12,13,anchor='w',text='Rekordy i wpisy w rozmowie według sieci',
                         font=self.font,fill=colors['text'])
        left=self.font.measure('Meshtastic')+26
        values=self.values or ((0,0),(0,0))
        peak=max(1,*(value for pair in values for value in pair))
        digits=max(self.font.measure(str(peak)),24)
        width=max(1,self.winfo_width()-left-digits-22)
        bars=(colors['accent'],'#6c4ba3' if colors is LIGHT else '#d890ef')
        for index,(label,pair) in enumerate(zip(('MeshCore','Meshtastic'),values)):
            y=42+index*46
            self.create_text(12,y+8,text=label,anchor='w',font=self.font,fill=colors['text'])
            for offset,value,color in zip((0,17),pair,bars):
                top=y+offset
                self.create_rectangle(left,top,left+width,top+10,fill=colors['raised'],outline='')
                if value:self.create_rectangle(left,top,left+width*value/peak,top+10,fill=color,outline='')
                self.create_text(left+width+5,top+5,text=str(value),anchor='w',font=self.font,fill=colors['text'])
        x=12
        for color,label in zip(bars,('Rekordy dekodera','Nowe wpisy w rozmowie')):
            self.create_rectangle(x,132,x+10,142,fill=color,outline='')
            self.create_text(x+15,137,text=label,anchor='w',font=self.font,fill=colors['muted'])
            x+=self.font.measure(label)+31


class Timeline(ttk.Frame):
    def __init__(self, parent, open_frame):
        super().__init__(parent, padding=8)
        self.open_frame = open_frame
        self.buckets = {}
        self.selected = None
        self.follow_latest = True
        self.rows = []
        header=ttk.Frame(self)
        header.pack(fill='x',pady=(0,4))
        ttk.Label(header,text='Oś czasu',style='Title.TLabel').pack(side='left')
        ttk.Button(header,text='Najnowsze ramki',command=self.resume_follow,style='MainStart.TButton').pack(side='right')
        ttk.Label(header,text='5 min · przedziały po 5 s',
                  style='MainMuted.TLabel').pack(side='left',padx=8)
        self.canvas = tk.Canvas(self, height=110, highlightthickness=0)
        self.plot_font=Font(root=self,family='Segoe UI',size=9)
        self.canvas.bind('<Configure>', lambda event: self.draw())
        self.canvas.bind('<Button-1>', self.select)
        from action_cursor import bind_canvas
        bind_canvas(self.canvas, lambda event: self.column_at(event.x) is not None)
        self.selection_summary=tk.StringVar()
        self.details=Disclosure(self,'Szczegóły przedziału')
        self.details.pack(side='bottom',fill='x')
        ttk.Label(self,textvariable=self.selection_summary,style='MainMuted.TLabel').pack(side='bottom',fill='x',pady=4)
        self.canvas.pack(fill='both',expand=True)
        self.detail = tk.StringVar()
        detail_label=ttk.Label(self.details.body,textvariable=self.detail,justify='left')
        detail_label.pack(anchor='w',pady=2)
        self.list_height=tk.StringVar(value='Auto')
        def resize_details(event=None):
            width,height=self.winfo_width(),self.winfo_height()
            detail_label.configure(wraplength=max(140,width-20))
            rows=1 if height<350 else 2 if height<420 else 3
            selected=self.list_height.get()
            if selected.isdecimal():
                rows=max(1,min(int(selected),(height-225)//23))
            if int(self.listing.cget('height'))!=rows:self.listing.configure(height=rows)
        self.bind('<Configure>',resize_details,add='+')
        listing_frame=ttk.Frame(self.details.body)
        listing_frame.pack(fill='x')
        colors=palette()
        self.listing=tk.Listbox(listing_frame,height=3,background=colors['panel'],foreground=colors['text'],
                                selectbackground=colors['soft'],selectforeground=colors['text'],exportselection=False)
        actions=ttk.Frame(listing_frame)
        actions.pack(side='right',padx=(6,0))
        ttk.Button(actions,text='Otwórz ramkę',command=self.open_selected).pack(side='right',padx=(6,0))
        ttk.Label(actions,text='Wiersze:').pack(side='left',padx=(0,6))
        ttk.Combobox(actions,state='readonly',width=5,textvariable=self.list_height,
                     values=('Auto','1','2','3','4','5','6','8','10')).pack(side='left')
        self.listing.pack(side='left',fill='both',expand=True)
        scrollbar=ttk.Scrollbar(listing_frame,orient='vertical',command=self.listing.yview)
        scrollbar.pack(side='right',fill='y')
        self.listing.configure(yscrollcommand=scrollbar.set)
        self.listing.bind('<Double-1>', self.open_selected)
        self.listing.bind('<Return>', self.open_selected)
        self.list_height.trace_add('write',lambda *_:resize_details())
        self.refresh_selection()

    def record(self, kind, value=1, stamp=None, row=None, label=''):
        bucket = int(time.time() if stamp is None else stamp) // STEP
        data = self.buckets.setdefault(bucket, (Counter(), []))
        if kind in ('queue', 'energy'):
            data[0][kind] = max(data[0][kind], value)
        else:
            data[0][kind] += value
        if row is not None:
            data[1].append((row, label))
        for old in tuple(self.buckets):
            if old < int(time.time()) // STEP - WINDOW:
                del self.buckets[old]

    def clear(self):
        self.buckets.clear()
        self.selected = None
        self.follow_latest = True
        self.refresh_selection()

    def draw(self):
        canvas = self.canvas
        colors=palette()
        canvas.configure(background=colors['panel'])
        canvas.delete('all')
        self.left=max(self.plot_font.measure(label) for _,label,_ in SERIES)+26
        height=canvas.winfo_height()
        lane=max(10,(height-26)//len(SERIES))
        lane_font=self.plot_font if lane>=self.plot_font.metrics('linespace') else ('Segoe UI',-max(8,lane-2))
        self.first = int(time.time()) // STEP - WINDOW + 1
        if self.follow_latest:
            latest = max((bucket for bucket, (_, rows) in self.buckets.items()
                          if rows and bucket >= self.first), default=None)
            if latest != self.selected:
                self.selected = latest
                self.refresh_selection()
        right=canvas.winfo_width()-12
        self.width=max(1,right-self.left)/WINDOW
        plot_bottom=6+lane*len(SERIES)
        for index in range(len(SERIES)):
            if not index%2:
                y=6+index*lane
                canvas.create_rectangle(4,y,right,y+lane,fill=colors['raised'],outline='')
        tick_step=12 if right-self.left>=5*(self.plot_font.measure('00:00:00')+8) else 24
        for column in range(0,WINDOW,tick_step):
            x=self.left+column*self.width
            canvas.create_line(x,6,x,plot_bottom,fill=colors['line'])
            canvas.create_text(x,plot_bottom+12,anchor='w',font=self.plot_font,
                               text=clock_label((self.first+column)*STEP),fill=colors['muted'])
        if self.selected is not None and 0 <= self.selected-self.first < WINDOW:
            x=self.left+(self.selected-self.first)*self.width
            canvas.create_rectangle(x,6,x+self.width,plot_bottom,fill=colors['soft'],outline=colors['accent'])
        for index, (key, label, color) in enumerate(SERIES):
            y=6+index*lane
            color=LIGHT_SERIES[index] if colors is LIGHT else color
            canvas.create_rectangle(8,y+lane/2-3,14,y+lane/2+3,fill=color,outline='')
            canvas.create_text(20,y+lane/2,anchor='w',text=label,font=lane_font,fill=colors['text'])
            values = [self.buckets.get(self.first + column, ({}, []))[0].get(key, 0) for column in range(WINDOW)]
            peak = max(1, *values)
            for column, value in enumerate(values):
                x=self.left+column*self.width
                if value:
                    bottom=y+lane-3
                    canvas.create_rectangle(x,bottom-max(2,(lane-7)*value/peak),
                                            x+max(1,self.width-1),bottom,fill=color,outline='')

    def column_at(self, x):
        if hasattr(self,'width') and self.left <= x < self.left + WINDOW*self.width:
            return int((x-self.left)/self.width)

    def select(self, event):
        column=self.column_at(event.x)
        if column is not None:
            self.follow_latest = False
            self.selected = self.first + column
            self.refresh_selection()
            self.draw()

    def resume_follow(self):
        self.follow_latest = True
        self.draw()
        self.refresh_selection()

    def refresh_selection(self):
        if self.selected is None:
            self.listing.delete(0, 'end')
            self.rows = []
            self.listing.insert('end', 'Brak odebranych ramek w ostatnich 5 minutach.')
            self.selection_summary.set('Kliknij przedział na wykresie, aby sprawdzić aktywność.')
            self.detail.set('Wybierz przedział, aby zobaczyć liczniki i listę ramek.')
            return
        data, rows = self.buckets.get(self.selected, ({}, []))
        counts=(f"RF: {data.get('energy',0)} · fragmenty: {data.get('burst',0)} · "
                f"CRC OK: {data.get('crc',0)} · błędy CRC: {data.get('bad_crc',0)}")
        events=(f"ramki: {len(rows)} · wiadomości: {data.get('messages',0)} · "
                f"kolejka (maks.): {data.get('queue',0)} · odrzucone: {data.get('drops',0)}")
        start=self.selected*STEP
        mode='Najnowsze' if self.follow_latest else 'Wybrany przedział'
        self.selection_summary.set(f'{mode} · {clock_label(start)}–{clock_label(start+STEP)} · ramki: {len(rows)}')
        self.detail.set(counts+'\n'+events)
        if rows and self.rows == [row for row, _ in rows]:
            return
        self.listing.delete(0, 'end')
        self.rows = [row for row, _ in rows]
        if not rows:
            self.listing.insert('end', 'Brak ramek w wybranym przedziale.')
        for _, label in rows:
            self.listing.insert('end', label)

    def open_selected(self, event=None):
        selected = self.listing.curselection()
        if selected and selected[0] < len(self.rows):
            self.open_frame(self.rows[selected[0]])


def copies_report(messages):
    groups = []
    first_paths = Counter()
    offsets = {'meshcore': [], 'meshtastic': []}
    for item in messages.items.values():
        records = sorted(
            (r for r in item['receptions'] if isinstance(r.get('received_at'), (int, float))),
            key=lambda r: r['received_at'],
        )
        if len(records) < 2 or records[0].get('proto') not in offsets:
            continue
        first = records[0]
        protocol = first['proto']
        if protocol == 'meshcore':
            tied_paths = {identity(r)[1] for r in records if r['received_at'] == first['received_at']}
            if len(tied_paths) == 1:
                first_paths[next(iter(tied_paths))] += 1
        details = []
        for index, record in enumerate(records):
            delay = record['received_at'] - first['received_at']
            if index:
                offsets[protocol].append(delay)
            details.append(f"  +{delay:.3f} s · {identity(record)[1]}")
        header = f"{clock_label(first['received_at'])} · {protocol} · {first.get('mc_channel', '—')} · {first.get('from') or '—'} · {len(records)} odbiorów"
        groups.append((first['received_at'], header, details))
    lines = ['Odstępy od pierwszego lokalnego odbioru (czas fragmentu I/Q).',
             'Ramki z tego samego fragmentu mogą mieć identyczny czas.']
    for protocol, delays in offsets.items():
        bins = [sum(delay < 1 for delay in delays),
                sum(1 <= delay < 5 for delay in delays),
                sum(delay >= 5 for delay in delays)]
        lines.append(f'{protocol} · kolejne kopie: <1 s: {bins[0]} · 1–<5 s: {bins[1]} · ≥5 s: {bins[2]}')
    lines.append('MeshCore · najczęściej pierwsze w grupach kopii (bez remisów tras): ' +
                 (', '.join(f'{path} ({count}×)' for path, count in first_paths.most_common(5)) or '—'))
    for _, header, details in sorted(groups, key=lambda group: group[0], reverse=True)[:100]:
        lines.extend(('', header, *details))
    return '\n'.join(lines)


def signal_history(parent, records, markers):
    window = tk.Toplevel(parent)
    window.title('Historia RSSI i SNR węzła')
    window.geometry('880x530')
    ttk.Label(window, text='Ostatnie 60 min · pomiary sygnału odebranego przez SDR.').pack(anchor='w', padx=8)
    canvas = tk.Canvas(window, height=190, background='#13212a', highlightthickness=0)
    canvas.pack(fill='x', padx=8)
    table = ttk.Treeview(window, columns=('time', 'kind', 'rssi', 'snr', 'route'), show='headings')
    for key, label, width in zip(table['columns'], ('Czas', 'Rola w ramce', 'RSSI', 'SNR', 'Ścieżka / przeskoki'),
                                 (85, 120, 75, 75, 400)):
        table.heading(key, text=label)
        table.column(key, width=width, stretch=key == 'route')
    scroll = ttk.Scrollbar(window, orient='vertical', command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    table.pack(fill='both', expand=True)
    now = time.time()
    start = now - 3600
    samples = sorted(((r, kind) for r, kind in records if start <= r.get('received_at', 0) <= now),
                     key=lambda sample: sample[0]['received_at'], reverse=True)

    def metric(record, field):
        value = record.get(field)
        return value if type(value) in (int, float) and math.isfinite(value) else None

    entries = [(r['received_at'], kind, metric(r, 'rssi'), metric(r, 'snr'), identity(r)[1])
               for r, kind in samples]
    rows = [(stamp, (clock_label(stamp), kind, '—' if rssi is None else rssi,
                     '—' if snr is None else snr, route)) for stamp, kind, rssi, snr, route in entries]
    rows.extend((stamp, (clock_label(stamp), 'Ustawienia', '—', '—', label))
                for stamp, label in markers if start <= stamp <= now)
    for _, values in sorted(rows, key=lambda row: row[0], reverse=True):
        table.insert('', 'end', values=values)

    def draw(event):
        canvas.delete('all')
        width = max(1, event.width - 110)
        for index, field, color in ((2, 'RSSI', '#6da9ff'), (3, 'SNR', '#59cb78')):
            top = 8 + (index - 2) * 78
            values = [entry[index] for entry in entries if entry[index] is not None]
            canvas.create_text(5, top + 15, anchor='w', fill=color, text=field)
            if not values:
                canvas.create_text(105, top + 15, anchor='w', fill=color, text='Brak pomiarów')
                continue
            low, high = min(values), max(values)
            canvas.create_text(5, top + 38, anchor='w', fill=color, text=f'{low:g} … {high:g}')
            for entry in entries:
                value = entry[index]
                if value is None:
                    continue
                x = 100 + (entry[0] - start) * width / 3600
                y = top + 62 - (48 * (value - low) / (high - low) if high > low else 24)
                canvas.create_oval(x-2, y-2, x+2, y+2, fill=color, outline='')
        for stamp, _ in markers:
            if start <= stamp <= now:
                x = 100 + (stamp - start) * width / 3600
                canvas.create_line(x, 5, x, 154, fill='#edaa42', dash=(3, 4))
        canvas.create_text(100, 173, anchor='w', fill='#b8c9d3', text=clock_label(start))
        canvas.create_text(100+width, 173, anchor='e', fill='#b8c9d3', text=clock_label(now))

    canvas.bind('<Configure>', draw)
