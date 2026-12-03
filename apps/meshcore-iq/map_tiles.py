"""Map tiles for the network map: OpenStreetMap from the internet (seven-day cache, only what is viewed)
or the downloaded offline map (Protomaps vector tiles drawn by vector_render).

UX53-r30: pluggable sources, PIL copies of tiles for smooth animated zoom (draw_scaled), place labels.
"""
import math,queue,threading,time,os,io
from pathlib import Path
from urllib.request import Request
from network_http import urlopen
from urllib.error import HTTPError
from email.utils import formatdate

def world(lat,lon,z):
    n=256*2**z;lat=max(-85.0511,min(85.0511,lat))
    return (lon+180)/360*n,(1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2*n

def location(x,y,z):
    n=256*2**z
    return math.degrees(math.atan(math.sinh(math.pi*(1-2*y/n)))),(x/n*360)%360-180

def exact_zoom(scale):return math.log2(max(.5,scale)*360/256)
def zoom(scale):return max(1,min(18,round(exact_zoom(scale))))
def scale_of(z):return 256*2**z/360

def restyle(data,look):
    """Grey or dark version of a tile (cache keeps the original PNG). Coloured routes stand out on it."""
    if look not in ('Szara','Ciemna'):return data
    try:
        from PIL import Image,ImageOps,ImageEnhance
        grey=ImageOps.grayscale(Image.open(io.BytesIO(data)).convert('RGB'))
        if look=='Ciemna':
            grey=ImageEnhance.Contrast(ImageOps.invert(grey)).enhance(1.15)
            image=ImageOps.colorize(grey,'#0b1220','#a9bccf')
        else:
            image=ImageOps.colorize(ImageEnhance.Contrast(grey).enhance(.8),'#6f757c','#f6f7f8')
        out=io.BytesIO();image.save(out,'PNG');return out.getvalue()
    except Exception:
        return data


class OsmSource:
    """tile.openstreetmap.org – only tiles that are on screen (OSM tile usage policy: no prefetch, no offline)."""
    workers=2
    attribution='© OpenStreetMap contributors · openstreetmap.org/copyright'
    def __init__(self,cache):self.cache=cache
    def load(self,key,look):
        z,x,y=key;p=self.cache/str(z)/str(x)/(str(y)+'.png')
        if p.exists() and time.time()-p.stat().st_mtime<604800:data=p.read_bytes()
        else:
            headers={'User-Agent':'RadioMesh-IQ/30 (+https://radiomesh.pl)'}
            if p.exists():headers['If-Modified-Since']=formatdate(p.stat().st_mtime,usegmt=True)
            try:
                with urlopen(Request(f'https://tile.openstreetmap.org/{z}/{x}/{y}.png',headers=headers),timeout=4) as response:data=response.read(524289)
                if len(data)>524288 or not data.startswith(b'\x89PNG'):raise ValueError('Niepoprawny kafelek mapy')
                try:
                    p.parent.mkdir(parents=True,exist_ok=True)
                    temporary=p.with_name(f'.{p.name}.{os.getpid()}.{threading.get_ident()}.tmp')
                    try:
                        temporary.write_bytes(data)
                        temporary.replace(p)
                    finally:
                        temporary.unlink(missing_ok=True)
                except OSError:
                    pass  # A cache write failure must not hide a valid tile.
            except HTTPError as exc:
                if exc.code!=304 or not p.exists():raise
                os.utime(p,None);data=p.read_bytes()
        from PIL import Image
        return Image.open(io.BytesIO(restyle(data,look))).convert('RGB'),[]


class VectorSource:
    """Downloaded offline map (offline_map.Store) drawn on this computer; rendered tiles are kept on disk."""
    workers=2
    attribution='© OpenStreetMap (ODbL) · Protomaps – mapa offline'
    VERSION=2
    def __init__(self,store,cache):
        self.store=store
        self.cache=Path(cache)
        stamp=f"{store.meta('build','') or ''}|{store.meta('generation',0)}|{self.VERSION}"
        import hashlib
        self.folder=self.cache/hashlib.sha1(stamp.encode()).hexdigest()[:12]
        self.lock=threading.Lock()
        self.cleaned=False
    def clean_old(self):
        """Rendered tiles of an older download are useless: remove those folders (our own cache)."""
        import shutil
        if not self.cache.is_dir():return
        for old in self.cache.iterdir():
            if old.is_dir() and old!=self.folder:shutil.rmtree(old,ignore_errors=True)
    def source_tile(self,z,x,y):
        for depth in range(0,z+1):
            key=(z-depth,x>>depth,y>>depth)
            data=self.store.get(*key)
            if data is not None:return key,data
        return None,None
    def load(self,key,look):
        import json
        from PIL import Image
        import vector_render
        if not self.cleaned:self.cleaned=True;self.clean_old()
        z,x,y=key;n=1<<z;x%=n
        p=self.folder/look/str(z)/str(x)/f'{y}.png';side=p.with_suffix('.json')
        if p.exists() and side.exists():
            try:return Image.open(p).convert('RGB'),[tuple(v) for v in json.loads(side.read_text(encoding='utf-8'))]
            except (OSError,ValueError):pass
        source,data=self.source_tile(z,x,y)
        image,labels=vector_render.render(data,z,x,y,source or (z,x,y),look)
        try:
            p.parent.mkdir(parents=True,exist_ok=True)
            image.save(p,'PNG');side.write_text(json.dumps(labels,ensure_ascii=False),encoding='utf-8')
        except OSError:pass
        return image,labels


class Tiles:
    def __init__(self,cache=None,source=None):
        from platform_paths import user_data
        self.cache=Path(cache) if cache else user_data()/'map-tiles'
        self.source=source or OsmSource(self.cache)
        self.tasks=queue.Queue(64);self.ready=queue.Queue();self.pending=set();self.wanted=set();self.images={};self.closed=False;self.error=''
        self.pil={};self.labels={}
        self.retry_at={}
        self.previews={}
        self.look='Kolorowa';self.generation=0
        self.request_order=[]
        self.scaled=None;self.mosaic=None
        for _ in range(getattr(self.source,'workers',1)):
            threading.Thread(target=self.worker,daemon=True).start()
    @property
    def attribution(self):return getattr(self.source,'attribution','')
    def worker(self):
        while not self.closed:
            try:key=self.tasks.get(timeout=.5)
            except queue.Empty:continue
            generation,look=self.generation,self.look
            try:
                if key not in self.wanted:
                    self.ready.put((key,None,None,generation))
                    continue
                self.ready.put((key,self.source.load(key,look),None,generation))
            except Exception as exc:self.ready.put((key,None,exc,generation))
    def update(self,tk):
        changed=False
        while True:
            try:key,result,error,generation=self.ready.get_nowait()
            except queue.Empty:break
            self.pending.discard(key)
            if generation!=self.generation:continue   # made for the previous map colours
            if error is not None:
                self.error=str(error)
                delay=60 if isinstance(error,HTTPError) and error.code in (403,429) else 10
                self.retry_at[key]=time.monotonic()+delay
            elif result is not None:
                try:
                    from PIL import ImageTk
                    image,labels=result
                    self.images[key]=ImageTk.PhotoImage(image)
                    self.pil[key]=image;self.labels[key]=labels
                    changed|=key in self.wanted
                except Exception:
                    self.error='Nie można wyświetlić kafelka mapy'
                    self.retry_at[key]=time.monotonic()+10
        if len(self.images)>160:
            for key in list(self.images):
                if key not in self.wanted:
                    self.images.pop(key);self.pil.pop(key,None);self.labels.pop(key,None)
                if len(self.images)<=160:break
        now=time.monotonic()
        self.retry_at={key:at for key,at in self.retry_at.items() if at>now}
        if not self.wanted-self.images.keys():self.error=''
        self.request_missing()
        return changed
    def preview(self,canvas,key):
        import tkinter as tk
        z,x,y=key
        parent=None
        for depth in range(1,min(z,4)+1):
            parent=self.images.get((z-depth,x>>depth,y>>depth))
            if parent is not None:break
        children=tuple(self.images.get((z+1,2*x+dx,2*y+dy))
                       for dy in range(2) for dx in range(2))
        if parent is None and not any(children):return None
        sources=(parent,children)
        cached=self.previews.get(key)
        if cached and cached[0]==sources:return cached[1]
        image=tk.PhotoImage(master=canvas,width=256,height=256)
        if parent is not None:
            factor=2**depth
            size=256//factor
            left,top=x%factor*size,y%factor*size
            image.tk.call(str(image),'copy',str(parent),'-from',left,top,left+size,top+size,
                          '-zoom',factor,factor)
        for index,child in enumerate(children):
            if child is not None:
                image.tk.call(str(image),'copy',str(child),'-to',128*(index%2),128*(index//2),
                              '-subsample',2,2)
        self.previews[key]=(sources,image)
        return image

    def draw(self,canvas,center,scale):
        z=zoom(scale);ox,oy=world(*center,z);w,h=canvas.winfo_width(),canvas.winfo_height();n=2**z
        wanted={}
        for x in range(math.floor((ox-w/2)/256),math.floor((ox+w/2)/256)+1):
            for y in range(max(0,math.floor((oy-h/2)/256)),min(n-1,math.floor((oy+h/2)/256))+1):
                key=(z,x%n,y)
                distance=(x*256+128-ox)**2+(y*256+128-oy)**2
                wanted[key]=min(wanted.get(key,distance),distance)
                image=self.images.get(key)
                if image is None:image=self.preview(canvas,key)
                if image is not None:
                    canvas.create_image(w/2+x*256-ox,h/2+y*256-oy,image=image,anchor='nw')
        self.wanted=set(wanted)
        self.request_order=sorted(wanted,key=wanted.get)
        self.previews={key:value for key,value in self.previews.items()
                       if key in wanted and key not in self.images}
        self.scaled=None;self.mosaic=None
        self.request_missing()
    def tile_or_ancestor(self,z,x,y):
        """PIL image for a tile, or the part of a loaded ancestor scaled up (None if nothing is loaded)."""
        image=self.pil.get((z,x,y))
        if image is not None:return image
        for depth in range(1,min(z,5)+1):
            parent=self.pil.get((z-depth,x>>depth,y>>depth))
            if parent is not None:
                factor=2**depth;size=256/factor
                left,top=(x%factor)*size,(y%factor)*size
                return parent.resize((256,256),box=(left,top,left+size,top+size))
        return None
    def draw_scaled(self,canvas,center,base,factor,fill='#000000'):
        """One frame of an animated zoom/fly: what is already loaded at level `base`, scaled by `factor`.
        Nothing new is requested here; sharp tiles load after the movement (draw)."""
        from PIL import Image,ImageTk
        w,h=max(1,canvas.winfo_width()),max(1,canvas.winfo_height());n=2**base
        ox,oy=world(*center,base)
        half_w,half_h=w/2/factor,h/2/factor
        x0,x1=math.floor((ox-half_w)/256),math.floor((ox+half_w)/256)
        y0,y1=math.floor((oy-half_h)/256),math.floor((oy+half_h)/256)
        if (x1-x0+1)*(y1-y0+1)>120:return False     # zoomed far out: too many tiles for one frame
        key=(base,x0,x1,y0,y1,len(self.pil),fill)
        if self.mosaic is None or self.mosaic[0]!=key:
            sheet=Image.new('RGB',((x1-x0+1)*256,(y1-y0+1)*256),fill)
            for x in range(x0,x1+1):
                for y in range(max(0,y0),min(n-1,y1)+1):
                    image=self.tile_or_ancestor(base,x%n,y)
                    if image is not None:sheet.paste(image,((x-x0)*256,(y-y0)*256))
            self.mosaic=(key,sheet)
        sheet=self.mosaic[1]
        left,top=ox-half_w-x0*256,oy-half_h-y0*256
        frame=sheet.resize((w,h),Image.Resampling.BILINEAR,box=(left,top,left+2*half_w,top+2*half_h))
        self.scaled=ImageTk.PhotoImage(frame,master=canvas)
        canvas.create_image(0,0,image=self.scaled,anchor='nw')
        return True
    def visible_labels(self,z=None):
        """Place labels of the tiles on screen, biggest first; a place repeated in neighbouring tiles counts once."""
        seen={};keys=self.wanted if z is None else {k for k in self.labels if k[0]==z}
        for key in keys:
            for label in self.labels.get(key,()):
                seen.setdefault((label[2],round(label[0],3),round(label[1],3)),label)
        return sorted(seen.values(),key=lambda label:-label[3])
    def request_missing(self):
        for key in self.request_order:
            if key in self.wanted and key not in self.images and key not in self.pending and key not in self.retry_at:
                self.pending.add(key)
                try:self.tasks.put_nowait(key)
                except queue.Full:
                    self.pending.discard(key)
                    break
    def set_look(self,look):
        """Switch map colours: drop shown tiles, they reload from the disk cache in the new colours."""
        if look==self.look:return
        self.look=look;self.generation+=1
        self.images.clear();self.pil.clear();self.labels.clear();self.previews.clear();self.pending.clear();self.retry_at.clear()
        self.mosaic=None
        self.request_missing()
    def close(self):self.closed=True;self.wanted.clear()


def draw_labels(canvas,labels,xy,w,h,colors,tag='live',limit=70):
    """Place names on top of the tiles: biggest first, no overlaps, never cut at tile edges."""
    text,halo=colors;taken=[];count=0
    for lat,lon,name,rank,kind in labels:
        x,y=xy(lat,lon)
        if not (-40<x<w+40 and -20<y<h+20):continue
        size=11 if kind=='country' else 10 if rank>=58 else 9 if kind=='locality' else 8
        weight='bold' if kind in ('country','region') or rank>=58 else 'normal'
        width=len(name)*size*.62+6;box=(x-width/2,y-size,x+width/2,y+size)
        if any(box[0]<b[2] and b[0]<box[2] and box[1]<b[3] and b[1]<box[3] for b in taken):continue
        taken.append(box)
        font=('Segoe UI',size,weight)
        for dx,dy in ((-1,0),(1,0),(0,-1),(0,1)):
            canvas.create_text(x+dx,y+dy,text=name,fill=halo,font=font,tags=tag)
        canvas.create_text(x,y,text=name,fill=text,font=font,tags=tag)
        count+=1
        if count>=limit:break
