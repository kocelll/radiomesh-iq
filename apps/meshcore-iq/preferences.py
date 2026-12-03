"""Local UI preferences only: explicit bindings, atomic writes, no sessions/keys."""
import json,os,re,math
from pathlib import Path

def path():
    from platform_paths import user_data
    return Path(os.environ['RADIOMESH_SETTINGS_PATH']) if os.environ.get('RADIOMESH_SETTINGS_PATH') else user_data()/'preferences.json'

class Preferences:
    def __init__(self,section,window,variables,widgets=None):
        self.section,self.window,self.variables=section,window,variables
        self.widgets=widgets or {};self.extra={};self.geometry=None;self.error=''
        self.factory_values={k:v.get() for k,v in self.variables.items()}
        self.factory_widgets={k:w.get() for k,w in self.widgets.items()}
        try:
            data=json.loads(path().read_text(encoding='utf-8'))
            self.saved=data.get(section,{}) if isinstance(data,dict) else {}
            if not isinstance(self.saved,dict):self.saved={}
        except (OSError,ValueError):self.saved={}
        window.bind('<Configure>',self.remember_geometry,add='+')
    def remember_geometry(self,event):
        if event.widget==self.window and not self.window.attributes('-fullscreen'):
            self.geometry=self.window.geometry()
    def restore(self):
        values=self.saved.get('values',{})
        if isinstance(values,dict):
            for key,var in self.variables.items():
                value=values.get(key)
                if isinstance(value,(str,bool,int,float)):
                    try:var.set(value)
                    except Exception:pass
        for key,widget in self.widgets.items():
            value=values.get(key)
            choices=list(widget.cget('values'))
            if value in choices:widget.set(value)
            elif isinstance(value,str):
                # Audio indices change after reconnect; match the device/API name.
                name=value.split(': ',1)[-1]
                matches=[v for v in choices if str(v).split(': ',1)[-1]==name]
                if len(matches)==1:widget.set(matches[0])
        geometry=self.saved.get('geometry')
        if isinstance(geometry,str) and re.fullmatch(r'\d+x\d+\+-?\d+\+-?\d+',geometry):
            width,height,x,y=map(int,re.findall(r'-?\d+',geometry))
            sw,sh=self.window.winfo_screenwidth(),self.window.winfo_screenheight()
            width=min(max(400,width),sw);height=min(max(300,height),sh)
            self.window.geometry(f'{width}x{height}+{max(0,min(x,sw-width))}+{max(0,min(y,sh-height))}')
        return self.saved.get('extra',{}) if isinstance(self.saved.get('extra'),dict) else {}
    def reset_values(self):
        # Keep the connected hardware and audio devices; reset parameters only.
        for key,var in self.variables.items():
            if key not in ('source','rsp_serial','index','rtl_index'):var.set(self.factory_values[key])
        for key,widget in self.widgets.items():
            if key in ('device','output','malahit_input'):continue
            value=self.factory_widgets[key]
            if value in list(widget.cget('values')):widget.set(value)
    def save(self,extra=None):
        try:
            if not self.window.attributes('-fullscreen'):self.geometry=self.window.geometry()
            target=path();target.parent.mkdir(parents=True,exist_ok=True)
            try:data=json.loads(target.read_text(encoding='utf-8'))
            except (OSError,ValueError):data={}
            if not isinstance(data,dict):data={}
            data[self.section]={'values':{**{k:v.get() for k,v in self.variables.items()},**{k:w.get() for k,w in self.widgets.items()}},
                                'geometry':self.geometry or self.saved.get('geometry'),'extra':extra if extra is not None else self.extra}
            temporary=target.with_suffix('.tmp');temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(target)
            self.error=''
        except (OSError,ValueError) as e:self.error='Nie zapisano ustawień: '+str(e)

def map_view(saved,center,scale):
    try:
        lat,lon=map(float,saved['center']);zoom=float(saved['scale'])
        if all(map(math.isfinite,(lat,lon,zoom))) and -85<=lat<=85 and -180<=lon<=180 and .001<=zoom<=250000:return (lat,lon),zoom
    except (KeyError,TypeError,ValueError):pass
    return center,scale

class PaneLayout:
    minimum_panel_height=55

    def __init__(self,pane,label='Wysokość tabeli',*,upper=None,lower_grows=True):
        import tkinter as tk
        from tkinter import ttk
        self.pane=pane
        self.ratios={}
        self.mode='normal'
        self.last_defaults=None
        self.required_minimums=()
        self.lower_grows=lower_grows
        self.bar=ttk.Frame(pane.master)
        self.row=ttk.Frame(self.bar)
        self.row.pack(fill='x')
        self.lower=ttk.Label(self.row,text=label)
        self.lower.pack(side='left',padx=(4,6))
        self.lower_value=tk.DoubleVar(pane)
        ttk.Scale(self.row,from_=0,to=100,variable=self.lower_value,length=120,
                  command=lambda value:self.move(-1,100-float(value) if self.lower_grows else float(value))).pack(side='left')
        self.upper_controls=ttk.Frame(self.bar)
        self.upper_value=tk.DoubleVar(pane)
        ttk.Label(self.upper_controls,text=upper or 'Wysokość widma').pack(side='left',padx=6)
        ttk.Scale(self.upper_controls,from_=0,to=100,variable=self.upper_value,length=120,
                  command=lambda value:self.move(0,float(value))).pack(side='left')
        self.has_upper=upper is not None
        self.reset_button=ttk.Button(self.row,text='Domyślne proporcje',command=self.reset,
                                     style='MapBar.TButton')
        self.reset_button.pack(side='right',padx=4)
        self.bar.bind('<Configure>',lambda event:self.place_upper(),add='+')
        pane.bind('<ButtonRelease-1>',lambda event:pane.after_idle(self.finish_drag),add='+')

    def finish_drag(self):
        self.capture()
        count=len(self.pane.panes())-1
        if self.last_defaults and any(self.pane.sashpos(i)<limit
                                      for i,limit in enumerate(self.required_minimums[:count])):
            defaults,minimums,maximums=self.last_defaults
            self.apply(self.mode,defaults,minimums=minimums,maximums=maximums,
                       required_minimums=self.required_minimums)

    def show_controls(self, label=None):
        count=len(self.pane.panes())
        if label is not None:self.lower.configure(text=label)
        if count<2:
            self.bar.pack_forget()
            return
        if not self.bar.winfo_manager():self.bar.pack(fill='x',before=self.pane)
        self.place_upper()
        self.sync_controls()

    def place_upper(self):
        if not self.has_upper or len(self.pane.panes())<3:
            self.upper_controls.pack_forget()
            return
        required=sum(widget.winfo_reqwidth() for widget in self.row.winfo_children())
        inline=self.bar.winfo_width()>=required+self.upper_controls.winfo_reqwidth()+28
        target=self.row if inline else self.bar
        if self.upper_controls.winfo_manager() and self.upper_controls.pack_info()['in']==target:
            return
        self.upper_controls.pack_forget()
        self.upper_controls.pack(in_=target,side='left' if inline else 'top',
                                 anchor='w',padx=6)

    def sync_controls(self):
        count=len(self.pane.panes())
        height=self.pane.winfo_height()
        if count>1 and height>1:
            percent=100*self.pane.sashpos(count-2)/height
            self.lower_value.set(100-percent if self.lower_grows else percent)
            self.upper_value.set(100*self.pane.sashpos(0)/height)

    def move(self,index,percent):
        count=len(self.pane.panes())
        height=self.pane.winfo_height()
        if count<2 or height<=100:return
        if index<0:index=count-2
        floor=min(self.minimum_panel_height,height//(2*count))
        start=self.pane.sashpos(index-1) if index else 0
        end=self.pane.sashpos(index+1) if index<count-2 else height
        if end-start>=2*floor:
            minimum=max(start+floor,self.required_minimums[index]
                        if index<len(self.required_minimums) else 0)
            position=min(end-floor,max(minimum,round(height*percent/100)))
            self.pane.sashpos(index,position)
        self.capture()

    def capture(self):
        if not isinstance(self.ratios,dict):self.ratios={}
        h=self.pane.winfo_height()
        if h>100 and len(self.pane.panes())>1:
            self.ratios[self.mode]=[self.pane.sashpos(i)/h for i in range(len(self.pane.panes())-1)]
            self.sync_controls()
    def reset(self):
        self.ratios.pop(self.mode,None)
        if self.last_defaults:
            defaults,minimums,maximums=self.last_defaults
            self.apply(self.mode,defaults,minimums=minimums,maximums=maximums,
                       required_minimums=self.required_minimums)
    def apply(self,mode,defaults,*,minimums=(),maximums=(),required_minimums=()):
        self.mode=mode
        self.last_defaults=(defaults,minimums,maximums)
        self.required_minimums=required_minimums
        self.show_controls()
        h=self.pane.winfo_height()
        if h<=100:return
        if not isinstance(self.ratios,dict):self.ratios={}
        ratios=self.ratios.get(mode)
        if isinstance(ratios,list) and len(ratios)==len(defaults) and all(
                isinstance(ratio,(int,float)) and .05<=ratio<=.95 for ratio in ratios):
            floor=min(self.minimum_panel_height,h//(2*(len(ratios)+1)))
            previous=0
            for i,ratio in enumerate(ratios):
                minimum=max(previous+floor,required_minimums[i] if i<len(required_minimums) else 0)
                position=min(h-floor*(len(ratios)-i),max(minimum,round(h*ratio)))
                if i<len(self.pane.panes())-1:self.pane.sashpos(i,position)
                previous=position
            self.sync_controls()
            return
        ratios=defaults
        for i,ratio in enumerate(ratios):
            if not isinstance(ratio,(int,float)) or not .05<=ratio<=.95:ratio=defaults[i]
            if i<len(self.pane.panes())-1:
                position=max(int(h*ratio),minimums[i] if i<len(minimums) else 0)
                if i<len(maximums):position=min(position,maximums[i])
                if self.pane.sashpos(i)!=position:self.pane.sashpos(i,position)
        self.sync_controls()
