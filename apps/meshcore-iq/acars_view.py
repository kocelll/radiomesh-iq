"""Message table for ACARS and VDL2 reception."""
import time
import tkinter as tk
from tkinter import ttk

from acars import DEFAULT_CHANNELS


class Messages(ttk.Frame):
    def __init__(self, parent, toggle_spectrum, vdl2_channels=()):
        super().__init__(parent)
        self.vdl2 = bool(vdl2_channels)
        self.count = 0
        self.messages = {}
        bar = ttk.Frame(self)
        bar.pack(fill='x', pady=(2, 4))
        ttk.Label(bar, text='Komunikaty VDL2' if self.vdl2 else 'Komunikaty ACARS', style='Title.TLabel').pack(side='left', padx=4)
        channels = 'Kanały VHF · ' + ' / '.join(f'{hz/1e6:.3f}' for hz in (vdl2_channels or DEFAULT_CHANNELS)) + ' MHz'
        if self.vdl2:
            ttk.Label(bar,text=channels,style='MainMuted.TLabel').pack(side='left',padx=8)
        else:
            self.spectrum_button = ttk.Button(bar,text='Widmo ▾',command=toggle_spectrum,style='MapBar.TButton')
            self.spectrum_button.pack(side='right', padx=4)
            ttk.Label(self,text=channels,style='MainMuted.TLabel').pack(anchor='w',padx=4)
        frame = ttk.Frame(self)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        identity = (('source', 'Nadawca'), ('destination', 'Odbiorca')) if self.vdl2 else (('registration', 'Rejestracja'),)
        fields = [('time', 'Czas', 84, 62), ('frequency', 'MHz', 96, 75)]
        fields += [(key, heading, 105, 80) for key, heading in identity]
        fields += [('label', 'Typ / etykieta' if self.vdl2 else 'Etykieta', 115, 68), ('text', 'Komunikat', 460, 160)]
        columns = tuple(field[0] for field in fields)
        self.table = ttk.Treeview(frame, columns=columns, show='headings',
                                  selectmode='browse', height=5, style='Mesh.Treeview')
        for key, heading, width, minimum in fields:
            self.table.heading(key, text=heading, anchor='w')
            self.table.column(key, width=width, minwidth=minimum, anchor='w')
        self.table.grid(row=0, column=0, sticky='nsew')
        vertical = ttk.Scrollbar(frame, command=self.table.yview)
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=self.table.xview)
        horizontal.grid(row=1, column=0, sticky='ew')
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.details_panel = ttk.Frame(frame)
        if self.vdl2:
            buttons = ttk.Frame(self.details_panel)
            buttons.pack(fill='x')
            self.raw_visible = False
            self.raw_button = ttk.Button(buttons,text='Surowe dane',command=self.toggle_raw)
            self.raw_button.pack(side='left')
            ttk.Button(buttons,text='Zwiń szczegóły',command=self.close_details).pack(side='right')
        else:
            self.details_panel.grid(row=2,column=0,columnspan=2,sticky='ew',pady=(4,0))
        self.details = tk.Text(self.details_panel, height=3 if self.vdl2 else 4, wrap='word', state='disabled')
        detail_scroll = ttk.Scrollbar(self.details_panel, command=self.details.yview)
        detail_scroll.pack(side='right',fill='y')
        self.details.pack(fill='x',expand=True)
        self.details.configure(yscrollcommand=detail_scroll.set)
        self.table.bind('<<TreeviewSelect>>', self.show_details)
        self.show_details()

    def add(self, message):
        self.count += 1
        key = str(self.count)
        self.messages[key] = message
        clock = time.strftime('%H:%M:%S', time.localtime(message['time']))
        hz = message.get('frequency')
        preview = ' '.join((message['text'] or '').split()) or message.get('protocol') or '—'
        identity = (message['source'], message['destination']) if self.vdl2 else (message['registration'],)
        self.table.insert('', 0, iid=key, values=(clock, f'{hz/1e6:.3f}' if hz else '—', *identity, message['label'], preview))
        if len(self.messages) > 500:
            oldest = next(iter(self.messages))
            del self.messages[oldest]
            self.table.delete(oldest)

    def clear(self):
        self.count = 0
        self.messages.clear()
        self.table.delete(*self.table.get_children())
        self.show_details()

    def toggle_raw(self):
        self.raw_visible = not self.raw_visible
        self.show_details()

    def close_details(self):
        self.table.selection_remove(*self.table.selection())
        self.show_details()

    def show_details(self, event=None):
        selected = self.table.selection()
        message = self.messages.get(selected[0]) if selected else None
        caption = 'Wybierz wiersz, aby odczytać cały komunikat.'
        if self.vdl2:
            if event is not None:self.raw_visible=False
            if not message:
                self.details_panel.grid_remove()
                self.raw_visible=False
                return
            self.details_panel.grid(row=2,column=0,columnspan=2,sticky='ew',pady=(4,0))
            self.raw_button.configure(text='Czytelny opis' if self.raw_visible else 'Surowe dane')
            if self.raw_visible:
                caption=message['details']
            else:
                hz=message['frequency']
                channel=f'{hz/1e6:.3f} MHz · ' if hz else ''
                desc=' · '.join(part for part in (message.get('frame_type'),message.get('protocol'),message.get('command')) if part)
                quality=[]
                if message.get('signal') is not None:quality.append(f"sygnał {message['signal']:.1f} dBFS")
                if message.get('ppm') is not None:quality.append(f"odchyłka {message['ppm']:+.2f} ppm")
                caption=channel+f"{message['source']} → {message['destination']} · ramka {desc or message['label']}"
                if quality:caption+='\n'+' · '.join(quality)
                caption+='\n'+(message['text'] or 'Ramka bez odczytanej treści tekstowej.')
        elif message:
            caption = f"Tryb {message['mode']} · blok {message['block']} · CRC OK"
            if message['continued']:
                caption += ' · dalszy ciąg w następnym bloku'
            caption += '\n' + (message['text'] or 'Ramka bez treści tekstowej.')
        self.details.configure(state='normal')
        self.details.delete('1.0', 'end')
        self.details.insert('1.0', caption)
        self.details.configure(state='disabled')
