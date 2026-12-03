"""Latest-wins tuning requests and marker dragging, separate from zoom gestures."""
import threading,time
class Tuning:
    def __init__(self):self.lock=threading.Lock();self.target=None
    def request(self,target):
        with self.lock:self.target=float(target)
    def take(self):
        with self.lock:target,self.target=self.target,None
        return target
    def clear(self):self.take()

class MarkerDrag:
    def __init__(self,window):
        self.w=window;self.canvas=window.spectrum.canvas;self.anchor=None;self.last=0;self.moved=False
        self.filter_drag=None
        tag='ScannerDial'+str(id(self));self.canvas.bindtags((tag,*self.canvas.bindtags()))
        for event,fn in [('<ButtonPress-1>',self.press),('<B1-Motion>',self.motion),('<ButtonRelease-1>',self.release)]:self.canvas.bind_class(tag,event,fn)
    def press(self,event):
        s=self.w.spectrum;bounds=s.plot_bounds
        if s.controls.selecting or getattr(event,'state',0)&1 or not bounds or s.plot.on_divider(event):return
        center=s.display_center
        if center is None:return
        left,right,low,high=bounds;dial=float(self.w.dial.get())-center
        y=getattr(event,'y',-1)
        edges=[edge for edge in self.w.filter_edges if abs(event.x-edge[0])<=6 and edge[1]<=y<=edge[2]]
        if edges:
            _,_,_,filter_dial,mode,ratio=min(edges,key=lambda edge:abs(event.x-edge[0]))
            self.anchor=(bounds,center,event.x)
            self.filter_drag=(filter_dial,mode,ratio)
            self.moved=False
            self.canvas.configure(cursor='sb_h_double_arrow')
            return 'break'
        x=left+(dial-low)/(high-low)*(right-left)
        if left<=event.x<=right and abs(event.x-x)<=10:
            self.anchor=(bounds,center,event.x);self.moved=False;self.canvas.configure(cursor='sb_h_double_arrow');return 'break'
    def move(self,event,final=False):
        from spectrum_controls import frequency_at
        bounds,center,_=self.anchor;left,right,_,_=bounds
        target=center+frequency_at(max(left,min(right,event.x)),*bounds)
        if self.filter_drag:
            dial,mode,ratio=self.filter_drag
            self.w.resize_filter(mode,(target-dial)/ratio)
        else:self.w.set_frequency(round(target),show_fragment=final)
    def motion(self,event):
        if self.anchor is None:return
        if abs(event.x-self.anchor[2])<3 and not self.moved:return 'break'
        self.moved=True
        if time.monotonic()-self.last>=.06:self.last=time.monotonic();self.move(event)
        return 'break'
    def release(self,event):
        if self.anchor is None:return
        if not self.moved:
            filter_click=self.filter_drag is not None
            self.anchor=None;self.filter_drag=None;self.canvas.configure(cursor='')
            return 'break' if filter_click else None
        self.move(event,True);self.anchor=None;self.filter_drag=None;self.canvas.configure(cursor='');return 'break'
