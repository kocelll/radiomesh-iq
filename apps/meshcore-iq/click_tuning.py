"""UI-thread retune coordinator: stop old stream before opening the new one."""
import time

class Retune:
    def __init__(self,window,thread,stop,start,status):
        self.window,self.thread,self.stop,self.start,self.status=window,thread,stop,start,status
        self.token=0;self.timer=None
    def cancel(self):
        self.token+=1;self.stop.set()
        if self.timer is not None:self.window.after_cancel(self.timer);self.timer=None
    def apply(self,label):
        pending=self.timer is not None
        if self.timer is not None:self.window.after_cancel(self.timer);self.timer=None
        self.token+=1;token=self.token
        worker=self.thread()
        if not worker or not worker.is_alive():
            if pending:
                def resume():
                    self.timer=None
                    if token==self.token:self.start()
                self.timer=self.window.after(80,resume)
            else:self.status(label+' · ustawiono; uruchom odbiór')
            return
        self.stop.set();deadline=time.monotonic()+8
        self.status(label+' · przestrajanie, krótki restart odbioru')
        def ready():
            self.timer=None
            if token!=self.token:return
            if self.thread() and self.thread().is_alive():
                if time.monotonic()>deadline:self.status('Nie zakończono poprzedniego odbioru; uruchom ponownie po Stop.');return
                self.timer=self.window.after(50,ready);return
            self.start()
        self.timer=self.window.after(50,ready)

def digital_values(mode,iq,hz,marker,values):
    hz=round(hz);get=lambda k:float(values[k])
    if mode.startswith('CW'):return {'offset' if iq else 'tone':hz}
    if mode=='WSPR':return {'offset':hz-1500} if iq else {}
    if mode in ('FT8','FT4','JS8'):return {'offset':hz if marker==mode else hz-1500} if iq else {}
    if mode=='PSK31':return {'offset':hz-round(get('tone'))} if iq else ({'tone':hz} if 150<=hz<=3300 else {})
    if mode=='MFSK16':
        from mfsk16 import TONE_RANGE
        return {'offset':hz-round(get('tone'))} if iq else ({'tone':hz} if TONE_RANGE[0]<=hz<=TONE_RANGE[1] else {})
    if mode=='Olivia':
        if iq:return {'offset':hz-round(get('tone'))}
        from olivia import parameters
        try:parameters(dict(values,tone=hz))
        except ValueError:return {}
        return {'tone':hz}
    mark=get('mark');shift=get('shift');offset=get('offset') if iq else 0
    if marker=='space':
        delta=hz-(mark+offset)
        return {'shift':round(delta)} if 10<=delta<=1000 else {}
    if marker=='mark':
        new_shift=mark+offset+shift-hz
        if not 10<=new_shift<=1000:return {}
        return {'offset':hz-mark,'shift':round(new_shift)} if iq else {'mark':hz,'shift':round(new_shift)}
    return {'offset':hz-mark} if iq else {'mark':hz}
