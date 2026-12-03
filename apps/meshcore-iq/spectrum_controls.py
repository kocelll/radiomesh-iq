"""Display controls; never resample or alter receiver/decoder input."""
import math,time,tkinter as tk
from tkinter import ttk
import numpy as np
from action_cursor import set_hand
from ui_theme import scope_palette

PREVIEW_MAX_HZ=15
PREVIEW_INPUT_HZ=3*PREVIEW_MAX_HZ


class AutoLevels:
    def __init__(self):
        self.reset()

    def reset(self):
        self.estimate = None
        self.updated_at = 0.0

    def measure(self, rows, now):
        elapsed = now - self.updated_at
        if self.estimate is not None and elapsed < 0.25:
            return self.estimate
        # Sample recent history and ignore holes in the scanner panorama.
        values = np.asarray(rows)
        recent = values[:20, ::max(1, values.shape[1] // 600)]
        valid = recent[np.isfinite(recent)]
        if not valid.size:
            return self.estimate or (-110.0, 35.0)
        # Noise median sits low on the scale (dark), so weak packets a few dB
        # above it stand out; a quiet band no longer stretches noise to cyan.
        noise, signal = np.percentile(valid, (50, 99.7))
        floor = max(-135.0, float(noise) - 6.0)
        span = min(85.0, max(42.0, float(signal) + 6.0 - floor))
        if self.estimate is not None:
            previous_floor, previous_span = self.estimate
            floor = previous_floor + min(1.0, elapsed / 0.8) * (floor - previous_floor)
            span = previous_span + min(1.0, elapsed / 1.5) * (span - previous_span)
        self.estimate = (floor, span)
        self.updated_at = now
        return self.estimate


class Controls(ttk.Frame):
    def __init__(self,parent,redraw,*,waterfall=True,compact_options=False):
        super().__init__(parent);self.last_row=0;self.redraw=redraw;self.selected=None;self.domain=None;self.domain_key=None;self.selecting=False
        self.default_speed=str(PREVIEW_MAX_HZ)
        self.auto_levels=AutoLevels()
        self.variables={'palette':tk.StringVar(self,'Według motywu'),'auto':tk.BooleanVar(self,True),'brightness':tk.DoubleVar(self,0),'contrast':tk.DoubleVar(self,70),'zoom':tk.StringVar(self,'1×'),'speed':tk.StringVar(self,self.default_speed),'passband':tk.BooleanVar(self,True)}
        v=self.variables
        v['markers']=tk.BooleanVar(self,True)
        self.has_waterfall=waterfall
        if waterfall:
            v['spectrum_only']=tk.BooleanVar(self,False)
            v['split_percent']=tk.DoubleVar(self,100/3)
        self.toolbar=ttk.Frame(self);self.toolbar.pack(fill='x')
        self.options_label='Opcje widma i wodospadu' if waterfall else 'Opcje widma'
        self.options=ttk.Button(self.toolbar,text=f'{self.options_label} ▾',command=self.toggle_options,style='MapBar.TButton')
        self.options.pack(side='left')
        if waterfall:
            self.view_button=ttk.Button(self.toolbar,text='Tylko widmo',style='MapBar.TButton',
                                       command=lambda:v['spectrum_only'].set(self.show_waterfall))
            self.view_button.pack(side='left',padx=4)
        ttk.Checkbutton(self.toolbar,text='Znaczniki',variable=v['markers']).pack(
            side='right',before=self.options,padx=4)
        self.panel=ttk.Frame(self)
        self.on_options_changed=None
        zoomrow=ttk.Frame(self.panel)
        ttk.Button(zoomrow,text='Zoom +',command=lambda:self.zoom_view(.5)).pack(side='left')
        ttk.Button(zoomrow,text='Zoom −',command=lambda:self.zoom_view(2)).pack(side='left',padx=3)
        self.full_button=ttk.Button(zoomrow,text='Reset zoomu',command=self.full_view)
        self.full_button.pack(side='left',padx=3)
        self.select_button=ttk.Button(zoomrow,text='Zaznacz pasmo',command=self.toggle_selection);self.select_button.pack(side='left',padx=3)
        self.cursor_info=tk.StringVar(value='')
        self.zoom_info=tk.StringVar(value='Kółko: zoom · Shift + przeciągnięcie: wybór zakresu')
        self.compact_help=ttk.Frame(self.toolbar) if compact_options else None
        zoom_help=self.compact_help if compact_options else ttk.Frame(self.panel)
        ttk.Label(zoom_help,textvariable=self.zoom_info,wraplength=360 if compact_options else 520).pack(side='left')
        ttk.Label(zoom_help if compact_options else zoomrow,textvariable=self.cursor_info).pack(side='right',padx=5)
        display=ttk.Frame(self.panel)
        passband=ttk.Checkbutton(self.panel if compact_options else display,text='Wypełnienie pasma',variable=v['passband'])
        if not compact_options:passband.pack(side='left')
        ttk.Label(display,text='Powiększenie').pack(side='left',padx=5)
        ttk.Combobox(display,textvariable=v['zoom'],values=('1×','2×','4×','8×'),state='readonly',width=4).pack(side='left')
        ttk.Button(display,text='Domyślne',command=self.reset).pack(side='left',padx=6)
        option_rows=[zoomrow,display,passband] if compact_options else [zoomrow,zoom_help,display]
        if waterfall:
            presets=ttk.Frame(self.panel)
            ttk.Checkbutton(presets,text='Automatyczne kolory',variable=v['auto']).pack(side='left')
            ttk.Label(presets,text='Paleta').pack(side='left',padx=(8,3))
            ttk.Combobox(presets,textvariable=v['palette'],values=('Według motywu','Klasyczna','Pulse','Jasna'),state='readonly',width=14).pack(side='left',padx=(0,6))
            for label,preset in [('Auto',(True,0,70)),('Słabe sygnały',(True,6,48)),('Silne sygnały',(False,-15,85))]:
                ttk.Button(presets,text=label,command=lambda values=preset:self.waterfall_preset(*values)).pack(side='left',padx=2)
            levels=ttk.Frame(self.panel)
            for key,label,low,high in [('brightness','Jasność',-30,30),('contrast','Zakres dB',20,120)]:
                ttk.Label(levels,text=label).pack(side='left',padx=5)
                ttk.Scale(levels,from_=low,to=high,variable=v[key],length=64 if compact_options else 80).pack(side='left')
            ttk.Label(levels,text='Maks. wierszy/s').pack(side='left',padx=5)
            ttk.Combobox(levels,textvariable=v['speed'],values=('1','2','5','8','12','15'),state='readonly',width=4).pack(side='left')
            option_rows.extend((presets,levels))
        # Picture behind the spectrum (r28): none, our offline map, or the user's own image.
        import spectrum_background
        # On the always-visible bar, so the open options do not take room from the waterfall.
        bgrow=ttk.Frame(self.toolbar);self.background_row=bgrow
        bgrow.pack(side='left',padx=(10,0))
        ttk.Label(bgrow,text='Tło').pack(side='left',padx=(0,3))
        self.background_choice=tk.StringVar(self,spectrum_background.choice_label())
        background_box=ttk.Combobox(bgrow,textvariable=self.background_choice,values=spectrum_background.CHOICES,state='readonly',width=16)
        background_box.pack(side='left')
        background_box.bind('<<ComboboxSelected>>',lambda event:self.pick_background())
        ttk.Label(bgrow,text='przygaszenie').pack(side='left',padx=(6,3))
        self.background_dim=tk.IntVar(self,spectrum_background.dim())
        dimmer=ttk.Scale(bgrow,from_=0,to=90,variable=self.background_dim,length=70)
        dimmer.pack(side='left')
        dimmer.bind('<ButtonRelease-1>',lambda event:(spectrum_background.set_dim(self.background_dim.get()),self.redraw()))
        if waterfall and compact_options:
            for row in (zoomrow,display,presets):
                for widget in row.winfo_children():
                    if isinstance(widget,ttk.Button):widget.configure(width=0)
            last_layout=None
            def arrange(event):
                nonlocal last_layout
                left=max(zoomrow.winfo_reqwidth(),presets.winfo_reqwidth(),levels.winfo_reqwidth())
                right=max(display.winfo_reqwidth(),passband.winfo_reqwidth())
                wide=max(zoomrow.winfo_reqwidth(),display.winfo_reqwidth())+max(
                    presets.winfo_reqwidth(),levels.winfo_reqwidth())+passband.winfo_reqwidth()+12
                if event.width>=wide:
                    rows=((zoomrow,presets),(display,levels,passband))
                elif event.width>=left+right+8:
                    rows=((zoomrow,display),(presets,passband),(levels,))
                else:
                    rows=tuple((widget,) for widget in option_rows)
                if rows==last_layout:return
                last_layout=rows
                for row,widgets in enumerate(rows):
                    for column,widget in enumerate(widgets):
                        widget.grid(row=row,column=column,sticky='w',padx=(0,4),pady=2)
                if self.on_options_changed:self.on_options_changed()
            for row,widget in enumerate(option_rows):
                widget.grid(row=row,column=0,sticky='w',pady=2)
            self.panel.bind('<Configure>',arrange)
        else:
            for widget in option_rows:widget.pack(fill='x',pady=0 if widget is zoom_help else 3)
        for key,var in v.items():var.trace_add('write',lambda *a,k=key:self.changed(k))

    def attach_split_control(self):
        if not self.has_waterfall:return
        self.split_control=ttk.Frame(self.master)
        ttk.Label(self.split_control,text='Wysokość wodospadu').pack(side='left',padx=(4,6))
        ttk.Scale(self.split_control,from_=72,to=20,variable=self.variables['split_percent'],
                  length=130,takefocus=True).pack(side='left',fill='x',expand=True,padx=(0,6))
        self.show_split_control()

    def show_split_control(self):
        # Allocate the bottom bar before the expanding canvas, including in short panes.
        self.split_control.pack(side='bottom',fill='x',before=self,pady=(2,0))

    @property
    def show_waterfall(self):
        return self.has_waterfall and not self.variables['spectrum_only'].get()
    def pick_background(self):
        import spectrum_background
        from tkinter import filedialog
        choice=self.background_choice.get()
        if choice==spectrum_background.CHOICES[0]:spectrum_background.set_source('')
        elif choice==spectrum_background.CHOICES[1]:spectrum_background.set_source('map')
        else:
            path=filedialog.askopenfilename(parent=self,title='Obrazek tła widma',
                                            filetypes=[('Obrazy','*.png *.jpg *.jpeg *.bmp *.gif *.webp'),('Wszystkie pliki','*.*')])
            if path:spectrum_background.set_source(path)
        self.background_choice.set(spectrum_background.choice_label())
        self.redraw()
    def toggle_options(self):
        opened=not self.panel.winfo_manager()
        if opened:
            self.panel.pack(fill='x')
            if self.compact_help:self.compact_help.pack(side='left',padx=4)
        else:
            self.panel.pack_forget()
            if self.compact_help:self.compact_help.pack_forget()
        self.options.configure(text=f"{self.options_label} {'▴' if opened else '▾'}")
        if self.on_options_changed:self.on_options_changed()
    def minimum_plot_pane_height(self, pane, plot_height=175):
        spectrum=self.master
        header_height=sum(widget.winfo_reqheight() for widget in spectrum.pack_slaves()
                          if widget is not spectrum.canvas)
        return min(max(0,pane.winfo_height()-80),header_height+plot_height+2)
    def changed(self,key):
        if key=='zoom':self.selected=None
        if key in ('auto','zoom'):self.auto_levels.reset()
        if key=='spectrum_only':
            if self.show_waterfall:
                self.options.pack(side='left',before=self.view_button)
                self.show_split_control()
                self.view_button.configure(text='Tylko widmo')
            else:
                if self.panel.winfo_manager():self.toggle_options()
                self.options.pack_forget()
                self.split_control.pack_forget()
                self.view_button.configure(text='Pokaż wodospad')
            if self.on_options_changed:self.on_options_changed()
        self.redraw()
    def toggle_selection(self):
        self.selecting=not self.selecting
        self.select_button.configure(text='Zaznaczanie ✓' if self.selecting else 'Zaznacz pasmo')
    def set_domain(self,key,*,keep_selection=False):
        if key!=self.domain_key:
            if not keep_selection:self.selected=None
            self.domain_key=key
            self.auto_levels.reset()
    def full_view(self):
        self.selected=None;self.selecting=False;self.select_button.configure(text='Zaznacz pasmo');self.variables['zoom'].set('1×');self.redraw()
    def select(self,start,end):
        if self.domain is None:return
        low,high=self.domain;minimum=(high-low)/128
        start,end=sorted((start,end));span=min(high-low,max(minimum,end-start))
        start=max(low,min((start+end-span)/2,high-span));self.selected=(start,start+span)
        self.auto_levels.reset()
        self.redraw()
    def zoom_view(self,factor,anchor=None):
        if self.domain is None:return
        start,end=getattr(self,'visible',self.domain)
        anchor=(start+end)/2 if anchor is None else max(start,min(end,anchor))
        span=(end-start)*factor;fraction=(anchor-start)/(end-start)
        self.select(anchor-span*fraction,anchor+span*(1-fraction))
    def reset(self):
        self.full_view()
        for key,value in dict(palette='Według motywu',auto=True,brightness=0,contrast=70,zoom='1×',speed=self.default_speed,passband=True,markers=True).items():self.variables[key].set(value)
        if self.has_waterfall:self.variables['split_percent'].set(100/3)
    def light_waterfall(self,light):
        """Waterfall palette name: follows the look unless chosen by hand."""
        palette=self.variables.get('palette')
        choice=palette.get() if palette is not None else 'Według motywu'
        if choice in ('Klasyczna','Jasna','Pulse'):return choice
        import ui_theme
        return 'Klasyczna'  # most legible in every look; Pulse stays selectable
    def waterfall_preset(self,auto,brightness,contrast):
        for key,value in dict(auto=auto,brightness=brightness,contrast=contrast).items():self.variables[key].set(value)
    def row_due(self):
        now=time.monotonic()
        rate=max(1,min(PREVIEW_MAX_HZ,float(self.variables['speed'].get())))
        interval=1/rate
        if now-self.last_row<interval-.002:return False
        self.last_row=max(now-interval*.25,self.last_row+interval)
        return True
    def poll_preview(self, paint, active, limit=lambda:PREVIEW_MAX_HZ):
        """Schedule fresh frames on a screen clock independent of reception."""
        deadline=0.0
        previous_rate=0
        def tick():
            nonlocal deadline,previous_rate
            if not active():
                previous_rate=0
                self.after(50,tick)
                return
            rate=min(limit(),max(1,float(self.variables['speed'].get())))
            now=time.monotonic()
            if rate!=previous_rate:
                previous_rate=rate
                deadline=now
            if now>=deadline:
                if not paint():
                    self.after(5,tick)
                    return
                interval=1/rate
                finished=time.monotonic()
                # Allow Tk to handle input and layout between expensive frames.
                deadline=max(deadline+interval,finished+max(interval*.25,finished-now))
            self.after(max(1,math.ceil((deadline-time.monotonic())*1000)),tick)
        self.after_idle(tick)
    def bounds(self,low,high,center,maximum_span=None):
        self.domain=(low,high)
        if self.selected is not None:
            a,b=self.selected;span=min(high-low,b-a);start=max(low,min(a,high-span))
            self.visible=(start,start+span)
            self.zoom_info.set(f'Powiększenie {(high-low)/span:.1f}× · widoczna szerokość {span:g} Hz · Reset zoomu przywraca zakres')
            return self.visible
        factor=int(self.variables['zoom'].get().rstrip('×'));span=(high-low)/factor
        if maximum_span is not None:span=min(span,maximum_span)
        start=max(low,min(center-span/2,high-span))
        self.visible=(start,start+span)
        self.zoom_info.set(f'Powiększenie {(high-low)/span:g}× · kółko: zoom · Shift + przeciągnięcie: wybór zakresu')
        return self.visible
    def levels(self,rows):
        v=self.variables;brightness=float(v['brightness'].get());span=float(v['contrast'].get())
        floor=-110.0
        if v['auto'].get():
            floor,automatic_span=self.auto_levels.measure(rows,time.monotonic())
            span=max(12.0,min(120.0,automatic_span*span/70))
        return floor-brightness,floor-brightness+span

def crop(db,rows,low,high,start,end):
    first=max(0,int((start-low)/(high-low)*(len(db)-1)))
    last=min(len(db),max(first+2,int((end-low)/(high-low)*(len(db)-1))+1))
    return db[first:last],rows[:,first:last]

def frequency_at(x,left,right,low,high):
    if not left<=x<=right:return None
    return low+(x-left)/(right-left)*(high-low)


class PlotInteraction:
    """Shared plot split and cursor readout, independent of tuning gestures."""
    def __init__(self,spectrum):
        self.spectrum=spectrum
        self.canvas=spectrum.canvas
        self.split=None
        self.dragging=False
        self.readout=None
        self.annotation=None
        tag='PlotInteraction'+str(id(self))
        self.canvas.bindtags((tag,*self.canvas.bindtags()))
        for event,fn in [('<ButtonPress-1>',self.press),('<B1-Motion>',self.drag),('<ButtonRelease-1>',self.release),
                         ('<Motion>',self.hover),('<Leave>',self.leave)]:
            self.canvas.bind_class(tag,event,fn)

    @staticmethod
    def split_limits(height,axis_height):
        available=max(1,height-axis_height)
        minimum=min(58,round(available*.37))
        reserved=min(36,round(available*.25))
        return minimum,max(minimum+1,available-reserved-4)

    def bottom(self,height,axis_height=30):
        split=self.spectrum.controls.variables['split_percent'].get()
        minimum,maximum=self.split_limits(height,axis_height)
        position=(max(20,min(72,split))-20)/52
        return round(minimum+(maximum-minimum)*position)

    def empty(self,left,right,low,high,center,rf=True):
        from frequency_axis import draw
        canvas=self.canvas
        height=canvas.winfo_height() if canvas.winfo_ismapped() else canvas.winfo_reqheight()
        if height<60:return
        axis_height=25 if height<145 else 30
        colors=scope_palette()
        show_waterfall=self.spectrum.controls.show_waterfall
        bottom=self.bottom(height,axis_height) if show_waterfall else height-axis_height
        canvas.configure(background=colors['waterfall'] if show_waterfall else colors['plot'])
        if show_waterfall:
            canvas.create_rectangle(0,0,max(canvas.winfo_width(),right+12),bottom+axis_height,
                                    fill=colors['plot'],outline='')
        draw(canvas,left,right,low,high,9,bottom,center,rf,grid=colors['grid'],labels=colors['label'])
        if show_waterfall:
            y=bottom+axis_height
            self.divider(left,right,y-3)
            canvas.create_text((left+right)/2,(height+y)/2,text='Wodospad czeka na próbki',fill=colors['time'])
        else:
            canvas.create_text((left+right)/2,(9+bottom)/2,text='Widmo czeka na próbki',fill=colors['label'])

    def divider(self,left,right,y):
        self.split=y
        colors=scope_palette()
        self.canvas.create_line(left,y,right,y,fill=colors['divider'],tags='plot-divider')
        x=(left+right)/2
        self.canvas.create_line(x-30,y,x+30,y,width=4,fill=colors['handle'],tags='plot-divider')

    def on_divider(self,event):
        return self.split is not None and abs(getattr(event,'y',-100)-self.split)<=6

    def press(self,event):
        if self.on_divider(event) and not self.spectrum.controls.selecting and not event.state&1:
            self.dragging=True
            return 'break'

    def drag(self,event):
        if not self.dragging:return
        height=max(1,self.canvas.winfo_height())
        split=self.spectrum.controls.variables['split_percent']
        axis_height=25 if height<145 else 30
        minimum,maximum=self.split_limits(height,axis_height)
        position=(self.bottom(height,axis_height)+event.y-self.split-minimum)/(maximum-minimum)
        percent=20+52*max(0,min(1,position))
        if abs(percent-split.get())>.8:
            split.set(percent)
        return 'break'

    def release(self,event):
        if self.dragging:
            self.dragging=False
            return 'break'

    def hover(self,event):
        if self.on_divider(event):
            self.canvas.configure(cursor='sb_v_double_arrow')
            self.spectrum.controls.cursor_info.set('')
            return
        if self.canvas.cget('cursor')=='sb_v_double_arrow':self.canvas.configure(cursor='')
        bounds=self.spectrum.plot_bounds
        set_hand(self.canvas, bool(bounds and bounds[0]<=event.x<=bounds[1]
                                   and self.spectrum.on_tune
                                   and not self.spectrum.controls.selecting and not event.state&1))
        if self.readout is None or not self.spectrum.plot_bounds:return
        center,db=self.readout
        left,right,low,high=self.spectrum.plot_bounds
        offset=frequency_at(event.x,left,right,low,high)
        label=''
        if offset is not None:
            label=f'{(center+offset)/1e6:.6f} MHz' if center is not None else f'{offset:,.0f} Hz'
            value=db[round((event.x-left)/(right-left)*(len(db)-1))]
            if np.isfinite(value):label+=f' · {value:.0f} dBFS'
            if self.annotation:
                name=self.annotation(event)
                if name:label+=' · '+name
        self.spectrum.controls.cursor_info.set(label)

    def leave(self,event):
        set_hand(self.canvas, False)
        self.spectrum.controls.cursor_info.set('')

    def time_axis(self,left,top,height,rows,timestamps):
        previous=-100
        now=time.monotonic()
        color=scope_palette()['time']
        for index in range(min(rows,len(timestamps))):
            timestamp=timestamps[index]
            if not timestamp:break
            y=top+index/max(1,rows-1)*(height-1)
            if y-previous<28:continue
            age=max(0,now-timestamp)
            label='teraz' if age<.5 else f'−{age:.0f} s' if age>=1 else f'−{age:.1f} s'
            self.canvas.create_text(left-6,y,anchor='e',text=label,fill=color,font=('Segoe UI',8),tags='waterfall-time')
            previous=y


class ZoomGesture:
    """Intercept selection gestures before click-to-tune, including scanner hooks."""
    def __init__(self,spectrum):
        self.s=spectrum;self.canvas=spectrum.canvas;self.start=None
        tag='WaterfallZoom'+str(id(self));self.canvas.bindtags((tag,*self.canvas.bindtags()))
        for event,fn in [('<ButtonPress-1>',self.press),('<B1-Motion>',self.motion),('<ButtonRelease-1>',self.release),('<MouseWheel>',self.wheel),('<Button-4>',self.wheel),('<Button-5>',self.wheel)]:self.canvas.bind_class(tag,event,fn)
    def press(self,event):
        if not (self.s.controls.selecting or (getattr(event,'state',0)&1)):return
        bounds=self.s.plot_bounds
        if bounds and bounds[0]<=event.x<=bounds[1]:self.start=(event.x,bounds)
        return 'break'
    def motion(self,event):
        if self.start is None:return
        x,bounds=self.start;left,right,_,_=bounds;x2=max(left,min(right,event.x))
        self.canvas.delete('zoom-selection')
        self.canvas.create_rectangle(min(x,x2),0,max(x,x2),self.canvas.winfo_height(),outline='#ffffff',fill='#277d8b',stipple='gray50',tags='zoom-selection')
        return 'break'
    def release(self,event):
        if self.start is None:
            if self.s.controls.selecting or (getattr(event,'state',0)&1):return 'break'
            return
        x,bounds=self.start;self.start=None;self.canvas.delete('zoom-selection')
        left,right,low,high=bounds;x2=max(left,min(right,event.x))
        if abs(x2-x)>=8:
            self.s.controls.select(frequency_at(x,*bounds),frequency_at(x2,*bounds))
            if self.s.controls.selecting:self.s.controls.toggle_selection()
        return 'break'
    def wheel(self,event):
        if not self.s.plot_bounds:return
        hz=frequency_at(event.x,*self.s.plot_bounds)
        if hz is None:return
        up=getattr(event,'num',None)==4 or getattr(event,'delta',0)>0
        self.s.controls.zoom_view(.5 if up else 2,hz)
        return 'break'
