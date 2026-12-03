"""Frequency-aligned HF sweep history. A sweep is sequential, never simultaneous."""
import time,tkinter as tk
import numpy as np
from spectrum_render import FFT_SIZE,averaged_db,waterfall_rgb,trace_points
from hf_scan import RATE
from ui_theme import LIGHT,palette,scope_palette

class History:
    depth=160
    def __init__(self,low,high):
        self.low=float(low);self.high=float(high)
        self.bins=min(8192,max(2,int((high-low)/(RATE/FFT_SIZE))))
        self.latest=np.full(self.bins,np.nan,dtype=np.float32)
        self.current=self.latest.copy();self.rows=np.full((self.depth,self.bins),np.nan,dtype=np.float32)
        self.row_times=np.zeros(self.depth+1)
        self.at=np.zeros(self.bins);self.pass_number=0;self.completed=0;self.center=None
    def begin_sweep(self):
        if np.any(np.isfinite(self.current)):
            self.rows[1:]=self.rows[:-1];self.rows[0]=self.current
            self.row_times[1:]=self.row_times[:-1]
            self.completed=min(self.depth,self.completed+1)
        self.current.fill(np.nan);self.row_times[0]=0;self.pass_number+=1
    def feed(self,z,center,at=None):
        z=np.asarray(z)
        if not len(z):return
        db=np.fft.fftshift(averaged_db(z-z.mean()))
        frequencies=center+np.fft.fftshift(np.fft.fftfreq(FFT_SIZE,1/RATE))
        valid=(frequencies>=self.low)&(frequencies<=self.high)&(abs(frequencies-center)<RATE*.4)&(abs(frequencies-center)>3000)
        index=np.clip(((frequencies[valid]-self.low)/(self.high-self.low)*self.bins).astype(int),0,self.bins-1)
        # Preserve narrow peaks when a broad scan needs a coarser display grid.
        pooled=np.full(self.bins,-np.inf,dtype=np.float32);np.maximum.at(pooled,index,db[valid])
        measured=np.isfinite(pooled);self.latest[measured]=pooled[measured];self.current[measured]=pooled[measured]
        self.at[measured]=time.monotonic() if at is None else at;self.center=center
        self.row_times[0]=time.monotonic()
    def snapshot(self):
        return dict(low=self.low,high=self.high,latest=self.latest.copy(),rows=np.vstack((self.current,self.rows)),
                    pass_number=self.pass_number,completed=self.completed,center=self.center,row_times=self.row_times.copy(),
                    coverage=float(np.mean(np.isfinite(self.current)))*100)

from spectrum import Spectrum
class ScanSpectrum(Spectrum):
    keep_zoom_on_tune=True
    def __init__(self,parent,*,monitor=None):
        self.panorama=None;self.wide=True;self.display_center=None
        self.view_focus=None;self.view_span=None
        super().__init__(parent,compact_options=True,monitor=monitor)
        self.caption=next(w for w in self.winfo_children() if w.winfo_class()=='TLabel' and w.cget('text').startswith('Widmo:'))
    def view_bounds(self,low,high,offset):
        if self.view_focus is not None and self.display_center is not None:
            offset=self.view_focus-self.display_center
        return self.controls.bounds(low,high,offset,self.view_span)
    def follow(self,frequency):
        if frequency!=self.view_focus and self.controls.selected is not None and self.display_center is not None:
            a,b=self.controls.selected
            middle=frequency-self.display_center
            self.controls.selected=(middle-(b-a)/2,middle+(b-a)/2)
        self.view_focus=frequency
    def set_display_center(self,center):
        if self.display_center is not None and self.controls.selected is not None:
            shift=self.display_center-center
            a,b=self.controls.selected
            if shift:self.controls.selected=(a+shift,b+shift)
        self.display_center=center
    def draw(self):
        show_waterfall=self.controls.show_waterfall
        if not self.wide or self.panorama is None:
            if hasattr(self,'caption'):
                caption='Bieżący fragment • dBFS / prążek FFT'
                self.caption.configure(text=caption+(' • wodospad: najnowsze u góry' if show_waterfall else ''))
            if self.latest:
                _,rate,c=self.latest
                self.set_display_center(c['frequency'])
                self.info.set(f"Fragment: środek {c['frequency']/1e6:.6f} MHz · wejście {rate/1000:g} kHz · FFT {FFT_SIZE}: {rate/FFT_SIZE:.1f} Hz/prążek")
            else:self.set_display_center(self.nominal[0])
            return super().draw()
        p=self.panorama;span=p['high']-p['low'];center=(p['high']+p['low'])/2
        caption='Widmo: ostatni pomiar każdej częstotliwości'
        self.caption.configure(text=caption+(' • wodospad: jeden wiersz na obieg • puste pola: brak pomiaru' if show_waterfall else ''))
        self.set_display_center(center)
        self.controls.set_domain(('panorama',p['low'],p['high']),keep_selection=True)
        low,high=self.view_bounds(-span/2,span/2,0)
        from spectrum_controls import crop
        db,rows=crop(p['latest'],p['rows'],-span/2,span/2,low,high)
        canvas=self.canvas;canvas.delete('all')
        w=max(320,canvas.winfo_width())
        h=canvas.winfo_height() if canvas.winfo_ismapped() else canvas.winfo_reqheight()
        self.plot.split=None
        self.plot.readout=None
        if h<60:return
        axis_height=25 if h<145 else 30
        left,right,top,bottom=62,w-12,12,self.plot.bottom(h,axis_height) if show_waterfall else h-axis_height
        ytop=bottom+axis_height
        light=palette() is LIGHT
        colors=scope_palette()
        grid,labels,trace=(colors[key] for key in ('grid','label','trace'))
        canvas.configure(background=colors['waterfall'] if show_waterfall else colors['plot'])
        if light and show_waterfall:canvas.create_rectangle(0,0,w,ytop,fill=colors['plot'],outline='')
        import spectrum_background
        spectrum_background.draw(canvas,left,top,right,bottom,colors['plot'])
        width=int(right-left);height=max(1,h-ytop-4);self.plot_bounds=(left,right,low,high)
        self.plot.readout=(center,db)
        xpos=lambda hz:left+(hz-low)/(high-low)*width
        for level in (0,-30,-60,-90,-120):
            y=top+(-level/120)*(bottom-top);canvas.create_line(left,y,right,y,fill=grid)
            canvas.create_text(left-6,y,text=str(level),anchor='e',fill=labels)
        finite=np.isfinite(db);edges=np.diff(np.r_[False,finite,False].astype(int));xs=np.linspace(left,right,len(db))
        for first,last in zip(np.flatnonzero(edges==1),np.flatnonzero(edges==-1)):
            if last-first>1:canvas.create_line(*trace_points(db[first:last],xs[first],xs[last-1],top,bottom),fill=trace,width=1.3,tags='hf-pan-trace')
        from frequency_axis import draw
        draw(canvas,left,right,low,high,top,bottom,center,grid=grid,labels=labels)
        if show_waterfall:
            samples=rows[np.isfinite(rows)]
            floor,ceiling=self.controls.levels(samples.reshape(1,-1)) if len(samples) else (-110,-40)
            rgb=waterfall_rgb(np.nan_to_num(rows,nan=-140),width,height,floor,ceiling,light=self.controls.light_waterfall(light))
            # Distinguish unmeasured cells from the lowest measured signal level.
            yi=np.rint(np.linspace(0,len(rows)-1,height)).astype(int)
            xi=np.rint(np.linspace(0,rows.shape[1]-1,width)).astype(int)
            rgb[~np.isfinite(rows[yi[:,None],xi[None,:]])]=[216,230,233] if light else [3,8,25]
            self.photo=tk.PhotoImage(master=canvas,data=f'P6\n{width} {height}\n255\n'.encode()+rgb.tobytes(),format='PPM')
            canvas.create_image(left,ytop,image=self.photo,anchor='nw')
            self.plot.divider(left,right,ytop-3)
            self.plot.time_axis(left,ytop,height,len(rows),p.get('row_times',()))
        plot_end=ytop+height if show_waterfall else bottom
        if p['center'] is not None and self.controls.variables['markers'].get():
            for boundary in (p['center']-RATE*.4,p['center']+RATE*.4):
                if low<=boundary-center<=high:canvas.create_line(xpos(boundary-center),top,xpos(boundary-center),plot_end,fill='#7894ac',dash=(3,6),tags='hf-pan-window')
        if self.on_overlay:self.on_overlay(canvas,dict(frequency=center,offset=0,bw=span),low,high,xpos,top,plot_end)
        if self.meter:self.meter.draw(right,top,bottom)
        self.info.set(f"Całe pasmo: {p['low']/1e6:.4f}–{p['high']/1e6:.4f} MHz · obieg {p['pass_number']} · zmierzone w obiegu {p['coverage']:.0f}% · odbiór kolejnych fragmentów")
