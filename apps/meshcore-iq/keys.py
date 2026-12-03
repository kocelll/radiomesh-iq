"""Local MeshCore channel key storage; no network or message sending."""
import base64, json, os, tempfile, sys
from pathlib import Path
PATH=Path(__file__).parent/'private/keys.json'
MT_DEFAULT=bytes.fromhex('d4f1bb3a20290759f0bcffabcf4e6901')
if getattr(sys,'frozen',False):
    from platform_paths import user_data
    PATH=user_data()/'private'/'keys.json'

def normalize(value,protocol='meshcore'):
    s=str(value).strip()
    if s.lower().startswith('0x'):s=s[2:]
    try:
        raw=bytes.fromhex(s) if len(s) in (32,64) else base64.b64decode(s,validate=True)
    except (ValueError,TypeError):raise ValueError('Klucz musi mieć 32 cyfry HEX lub poprawny Base64 dla 16 bajtów.') from None
    if protocol not in ('meshcore','meshtastic'):raise ValueError('Nieznany protokół klucza.')
    if protocol=='meshtastic' and len(raw)==1 and raw[0]:
        raw=MT_DEFAULT[:-1]+bytes([(MT_DEFAULT[-1]+raw[0]-1)&255])
    if len(raw) not in ((16,32) if protocol=='meshtastic' else (16,)):raise ValueError('MeshCore: 16 bajtów. Meshtastic: pełny klucz AES 16 lub 32 bajty; dla AQ== użyj domyślnego klucza.')
    return raw.hex()

def load(path=PATH):
    if not path.exists():
        from platform_paths import resource
        seed=resource('public-channels.json')
        if seed.exists():
            return load(seed)
        return {'meshcore_default':{'enabled':True},'keys':[]}
    data=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or not isinstance(data.get('keys'),list):raise ValueError('Niepoprawny lokalny magazyn kluczy.')
    for row in data['keys']:row['key']=normalize(row['key'],row.get('protocol','meshcore'))
    return data

def save(data,path=PATH):
    path.parent.mkdir(parents=True,exist_ok=True)
    # Validate everything before replacing the current key store.
    clean={'meshcore_default':{'enabled':bool(data.get('meshcore_default',{}).get('enabled',True))},'try_default':bool(data.get('try_default',True)),'meshtastic_plaintext':bool(data.get('meshtastic_plaintext',True)),'keys':[]}
    clean['meshtastic_wawtest']=bool(data.get('meshtastic_wawtest',True))
    for row in data['keys']:
        proto=row.get('protocol','meshcore');name=str(row.get('name','Kanał'))[:100]
        clean['keys'].append({'name':name,'label':name,'key':normalize(row['key'],proto),
                              'protocol':proto,'scope':'all','enabled':bool(row.get('enabled',True))})
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.keys-',suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(clean,f,ensure_ascii=False,indent=2)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def parse_import(text,protocol='meshcore'):
    text=text.lstrip('\ufeff').strip()
    if not text:raise ValueError('Plik jest pusty.')
    if text.startswith(('[','{')):
        data=json.loads(text);rows=data.get('keys') if isinstance(data,dict) else data
        if not isinstance(rows,list):raise ValueError('JSON: wymagana lista lub obiekt z listą keys.')
    else:
        rows=[]
        for line in text.splitlines():
            line=line.strip()
            if not line or line.startswith('//'):continue
            # TSV avoids confusing Base64 padding with a name separator.
            pair=line.split('\t',1)
            rows.append({'name':pair[0] if len(pair)>1 else f'Kanał {len(rows)+1}', 'key':pair[-1]})
    parsed=[]
    for i,row in enumerate(rows,1):
        if not isinstance(row,dict) or 'key' not in row:raise ValueError(f'Pozycja {i}: brak pola key.')
        proto=row.get('protocol',protocol)
        try:key=normalize(row['key'],proto)
        except ValueError:raise ValueError(f'Pozycja {i}: niepoprawny klucz (wymagane 16 bajtów HEX/Base64).') from None
        parsed.append({'name':str(row.get('name',f'Kanał {i}'))[:100], 'key':key,'protocol':proto,'enabled':bool(row.get('enabled',True))})
    return parsed

def merge(current,new):
    seen={(row.get('protocol','meshcore'),normalize(row['key'],row.get('protocol','meshcore'))) for row in current['keys']};added=0
    for row in new:
        marker=(row.get('protocol','meshcore'),row['key'])
        if marker not in seen:current['keys'].append(row);seen.add(marker);added+=1
    return added

def dialog(parent):
    import tkinter as tk
    from tkinter import ttk,messagebox,filedialog
    try:data=load()
    except Exception:
        messagebox.showerror('Klucze','Nie udało się odczytać magazynu kluczy. Plik zachowano.');return
    w=tk.Toplevel(parent);w.title('Klucze MeshCore / Meshtastic');w.geometry('760x580')
    f=ttk.Frame(w,padding=12);f.pack(fill='both',expand=True)
    ttk.Label(f,text='Klucze pozostają na tym komputerze. Zmiany obowiązują od kolejnego fragmentu.').pack(anchor='w')
    default=tk.BooleanVar(value=data.get('meshcore_default',{}).get('enabled',True))
    ttk.Checkbutton(f,text='Używaj publicznego domyślnego klucza MeshCore',variable=default).pack(anchor='w',pady=8)
    mtdefault=tk.BooleanVar(value=data.get('try_default',True))
    ttk.Checkbutton(f,text='Meshtastic: domyślny publiczny klucz (AQ==)',variable=mtdefault).pack(anchor='w')
    mtplain=tk.BooleanVar(value=data.get('meshtastic_plaintext',True))
    mtwaw=tk.BooleanVar(value=data.get('meshtastic_wawtest',True))
    ttk.Checkbutton(f,text='Meshtastic: PLwaw bez szyfrowania (AA==); hash nie potwierdza nazwy',variable=mtplain).pack(anchor='w')
    protocol=tk.StringVar(value='meshcore')
    ttk.Combobox(f,textvariable=protocol,values=['meshcore','meshtastic'],state='readonly').pack(anchor='w')
    tree=ttk.Treeview(f,columns=('name','enabled'),show='headings',height=9)
    tree.heading('name',text='Nazwa kanału');tree.heading('enabled',text='Włączony');tree.pack(fill='both',expand=True)
    def refresh():
        tree.delete(*tree.get_children())
        tree.insert('', 'end',iid='mediumfast',values=('meshtastic / MediumFast — AQ==, publiczny domyślny','tak' if mtdefault.get() else 'nie'))
        tree.insert('', 'end',iid='plwaw',values=('meshtastic / PLwaw — AA==, bez szyfrowania','tak' if mtplain.get() else 'nie'))
        tree.insert('', 'end',iid='wawtest',values=('meshtastic / WAWtest — QQ==','tak' if mtwaw.get() else 'nie'))
        for i,r in enumerate(data['keys']):tree.insert('', 'end',iid=str(i),values=(r.get('protocol','meshcore')+' / '+r['name'],'tak' if r['enabled'] else 'nie'))
    for option in (mtdefault,mtplain,mtwaw):option.trace_add('write',lambda *args:refresh())
    form=ttk.Frame(f);form.pack(fill='x',pady=8)
    ttk.Label(form,text='Nazwa').grid(row=0,column=0,sticky='w');name=tk.StringVar();ttk.Entry(form,textvariable=name,width=25).grid(row=1,column=0,padx=4)
    ttk.Label(form,text='Klucz HEX/Base64: MeshCore 16 B, Meshtastic 16/32 B').grid(row=0,column=1,sticky='w');key=tk.StringVar();ttk.Entry(form,textvariable=key,show='*',width=42).grid(row=1,column=1,padx=4)
    def add():
        try:r={'name':name.get().strip() or 'Kanał','key':normalize(key.get(),protocol.get()),'protocol':protocol.get(),'enabled':True}
        except ValueError as e:messagebox.showerror('Klucz',str(e),parent=w);return
        if not merge(data,[r]):messagebox.showinfo('Klucz','Ten klucz już jest na liście.',parent=w)
        key.set('');name.set('');refresh()
    def imported():
        p=filedialog.askopenfilename(parent=w,filetypes=[('Klucze JSON/TXT','*.json *.txt'),('Wszystkie','*.*')])
        if not p:return
        try:
            if Path(p).stat().st_size>1024*1024:raise ValueError('Plik jest większy niż 1 MB.')
            rows=parse_import(Path(p).read_text(encoding='utf-8-sig'),protocol.get());n=merge(data,rows)
        except Exception as e:
            messagebox.showerror('Import',str(e) if isinstance(e,ValueError) and not isinstance(e,json.JSONDecodeError) else 'Niepoprawny plik. Żadne klucze nie zostały dodane.',parent=w);return
        refresh();messagebox.showinfo('Import',f'Dodano {n} nowych kluczy. Kliknij Zapisz.',parent=w)
    def toggle():
        for s in tree.selection():
            if s=='mediumfast':mtdefault.set(not mtdefault.get())
            elif s=='plwaw':mtplain.set(not mtplain.get())
            elif s=='wawtest':mtwaw.set(not mtwaw.get())
            else:data['keys'][int(s)]['enabled']=not data['keys'][int(s)]['enabled']
        refresh()
    def remove():
        selected=tree.selection()
        if 'mediumfast' in selected:mtdefault.set(False)
        if 'plwaw' in selected:mtplain.set(False)
        if 'wawtest' in selected:mtwaw.set(False)
        for i in sorted((int(s) for s in selected if s not in ('mediumfast','plwaw','wawtest')),reverse=True):del data['keys'][i]
        refresh()
    def commit():
        data['meshcore_default']={'enabled':default.get()}
        data['try_default']=mtdefault.get()
        data['meshtastic_plaintext']=mtplain.get()
        data['meshtastic_wawtest']=mtwaw.get()
        try:save(data)
        except Exception:messagebox.showerror('Zapis','Nie udało się zapisać kluczy.',parent=w);return
        w.destroy()
    buttons=ttk.Frame(f);buttons.pack(fill='x')
    for title,fn in [('Dodaj',add),('Import JSON/TXT',imported),('Włącz/wyłącz',toggle),('Usuń',remove),('Zapisz',commit)]:ttk.Button(buttons,text=title,command=fn).pack(side='left',padx=3)
    ttk.Label(f,text='TXT: jeden klucz na wiersz albo nazwa + tabulator + klucz.\nMagazyn jest plikiem jawnym; nie dołączaj go do publikacji ani paczki aplikacji.').pack(anchor='w',pady=10)
    refresh()
