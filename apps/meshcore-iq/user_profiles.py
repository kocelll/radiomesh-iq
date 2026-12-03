"""Named local receiver settings, using the same explicit bindings as preferences."""
import json
from datetime import datetime
from preferences import path


def profile_path():
    return path().with_name('receiver-profiles.json')


class Profiles:
    def __init__(self, preferences, busy, changed=lambda: None):
        self.preferences=preferences;self.busy=busy;self.changed=changed

    def read(self):
        try:
            data=json.loads(profile_path().read_text(encoding='utf-8'))
        except FileNotFoundError:return {}
        if not isinstance(data,dict):raise ValueError('Nieprawidłowy plik profili')
        return data

    def entries(self):
        entries=self.read().get(self.preferences.section,{})
        if not isinstance(entries,dict):raise ValueError('Nieprawidłowa lista profili')
        return entries

    def write(self,data):
        target=profile_path();target.parent.mkdir(parents=True,exist_ok=True)
        temporary=target.with_suffix('.tmp')
        temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target)

    def save(self,name):
        name=name.strip()
        if not name or len(name)>80:raise ValueError('Nazwa musi mieć od 1 do 80 znaków')
        data=self.read();entries=data.setdefault(self.preferences.section,{})
        p=self.preferences
        entries[name]={'updated':datetime.now().isoformat(timespec='seconds'),
                       'values':{**{k:v.get() for k,v in p.variables.items()},**{k:w.get() for k,w in p.widgets.items()}}}
        self.write(data)

    def delete(self,name):
        data=self.read();data.get(self.preferences.section,{}).pop(name,None);self.write(data)

    def apply(self,name):
        if self.busy():raise ValueError('Zatrzymaj odbiór i zaczekaj na jego zakończenie przed wczytaniem profilu.')
        entry=self.entries()[name]
        if not isinstance(entry,dict) or not isinstance(entry.get('values'),dict):raise ValueError('Nieprawidłowy profil')
        p=self.preferences;saved=p.saved
        values=entry['values'];device=values.get('device')
        if device and not str(values.get('source','')).startswith(('RTL','Sieć')) and 'device' in p.widgets:
            choices=list(p.widgets['device'].cget('values'))
            matches=[v for v in choices if str(v).split(': ',1)[-1]==str(device).split(': ',1)[-1]]
            if device not in choices and len(matches)!=1:
                raise ValueError('Wejście zapisane w profilu jest niedostępne. Podłącz urządzenie, odśwież wejścia i spróbuj ponownie.')
        try:
            p.saved={'values':entry['values']}
            p.restore();self.changed();p.restore()
        finally:p.saved=saved
        return entry

    def open(self):
        import tkinter as tk
        from tkinter import ttk,messagebox
        parent=self.preferences.window
        w=tk.Toplevel(parent);w.title('Moje profile — '+{'mesh':'Mesh / APRS','digital':'CW / RTTY / FT8','aviation':'Lotnictwo'}.get(self.preferences.section,''));w.geometry('580x410')
        f=ttk.Frame(w,padding=12);f.pack(fill='both',expand=True)
        ttk.Label(f,text='Zapisz ustawienia pod własną nazwą. Wczytywanie po zatrzymaniu odbioru.',wraplength=540).pack(anchor='w')
        listing=tk.Listbox(f,height=8,exportselection=False);listing.pack(fill='both',expand=True,pady=8)
        name=tk.StringVar();ttk.Entry(f,textvariable=name).pack(fill='x')
        status=tk.StringVar();ttk.Label(f,textvariable=status,wraplength=540).pack(anchor='w',pady=6)
        ttk.Label(f,text='Bez kluczy kanałów, adresów API, zapisu sesji i Bias-Tee.\nProfil nie uruchamia odbioru. Malahit przestrój ręcznie.',wraplength=540).pack(anchor='w')
        def refresh():
            listing.delete(0,'end')
            try:
                for key in sorted(self.entries(),key=str.casefold):listing.insert('end',key)
            except (OSError,ValueError) as e:status.set(str(e))
        def select(event=None):
            if listing.curselection():name.set(listing.get(listing.curselection()[0]))
        listing.bind('<<ListboxSelect>>',select)
        def act(action):
            key=name.get().strip()
            try:
                if action=='save':
                    if key in self.entries() and not messagebox.askyesno('Zastąpić profil?',f'Zastąpić zapisane ustawienia „{key}”?',parent=w):return
                    self.save(key);status.set('Zapisano: '+key)
                elif action=='load':self.apply(key);status.set('Wczytano: '+key+' · uruchom odbiór przyciskiem Start')
                else:self.delete(key);status.set('Usunięto: '+key)
                refresh()
            except (OSError,ValueError,KeyError) as e:status.set(str(e))
        row=ttk.Frame(f);row.pack(fill='x',pady=8)
        for label,action in [('Zapisz bieżące','save'),('Wczytaj','load'),('Usuń','delete')]:ttk.Button(row,text=label,command=lambda a=action:act(a)).pack(side='left',padx=3)
        ttk.Button(row,text='Zamknij',command=w.destroy).pack(side='right')
        refresh()
