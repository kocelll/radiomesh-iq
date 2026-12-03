"""Preview-only FFT and smooth waterfall rendering, independent of decoding."""
from functools import lru_cache
import math
import numpy as np

FFT_SIZE = 4096
PREVIEW_SAMPLES = 16384
HISTORY_ROWS = 420
COLORS = np.array([[3,8,25],[10,42,130],[0,175,205],[85,225,65],
                   [255,210,20],[255,60,20],[255,255,255]], dtype=np.float32)
LIGHT_COLORS = np.array([[237,248,248],[168,222,219],[69,177,174],[6,104,116],
                         [188,137,24],[186,68,37],[105,27,41]], dtype=np.float32)
_axis = np.linspace(0, len(COLORS)-1, 256)


def _color_lut(colors):
    return np.stack([np.interp(_axis, np.arange(len(colors)), colors[:,i]) for i in range(3)], axis=1).astype(np.uint8)


# Home Pulse: noise sinks into warm black, signals rise through amber to cream.
PULSE_COLORS = np.array([[12,9,7],[74,40,20],[168,90,30],[232,150,50],
                         [250,204,110],[255,236,190],[255,255,250]], dtype=np.float32)
_lut = _color_lut(COLORS)
_light_lut = _color_lut(LIGHT_COLORS)
_pulse_lut = _color_lut(PULSE_COLORS)
PALETTES = {'Klasyczna': _lut, 'Jasna': _light_lut, 'Pulse': _pulse_lut}


def _palette(light):
    """light: False/True (classic/light) or a palette name from PALETTES."""
    if isinstance(light, str):
        return PALETTES.get(light, _lut)
    return _light_lut if light else _lut


def averaged_db(data, size=FFT_SIZE):
    data = np.asarray(data)
    if len(data) < size: data = np.pad(data, (size-len(data), 0))
    starts = np.linspace(0, len(data)-size, min(4, 1+(len(data)-size)//(size//2)), dtype=int)
    window = np.hanning(size)
    blocks = np.stack([data[start:start+size] for start in starts])
    fft = np.fft.fft(blocks*window, axis=1)/window.sum()
    power = np.mean(np.abs(fft)**2, axis=0)
    return 10*np.log10(np.maximum(power, 1e-14))


@lru_cache(maxsize=24)
def _pixel_weights(source,target):
    axis=np.linspace(0,source-1,target)
    left=axis.astype(int)
    fraction=(axis-left).astype(np.float32)
    return left,np.minimum(left+1,source-1),1-fraction,fraction


def waterfall_rgb(rows, width, height, floor=-110, ceiling=-20, *, light=False):
    """Interpolate measured dB values at display pixels; color via a small LUT."""
    rows = np.asarray(rows, dtype=np.float32)
    x0,x1,wx0,wx1=_pixel_weights(rows.shape[1],width)
    y0,y1,wy0,wy1=_pixel_weights(rows.shape[0],height)
    if height*rows.shape[1]<width*rows.shape[0]:
        vertical=rows[y0]*wy0[:,None]+rows[y1]*wy1[:,None]
        values=vertical[:,x0]*wx0+vertical[:,x1]*wx1
    else:
        horizontal=rows[:,x0]*wx0+rows[:,x1]*wx1
        values=horizontal[y0]*wy0[:,None]+horizontal[y1]*wy1[:,None]
    values-=floor
    values*=255/max(1,ceiling-floor)
    indices=np.clip(values,0,255,out=values).astype(np.uint8)
    return _palette(light)[indices]


def waterfall_native_rgb(rows, width, height, floor, ceiling, *, light=False):
    """Keep one measured row per pixel and preserve narrow peaks on downsampling."""
    visible = rows[:height]
    if visible.shape[1] > width:
        edges = np.linspace(0, visible.shape[1], width+1, dtype=int)
        values = np.maximum.reduceat(visible, edges[:-1], axis=1)
    else:
        x = np.linspace(0, visible.shape[1]-1, width, dtype=np.float32)
        left = x.astype(np.intp)
        fraction = x-left.astype(np.float32)
        right = np.minimum(left+1, visible.shape[1]-1)
        values = visible[:,left]*(1-fraction)+visible[:,right]*fraction
    values -= floor
    values *= 255 / max(1, ceiling-floor)
    np.clip(values, 0, 255, out=values)
    return _palette(light)[values.astype(np.uint8)]


def display_range(floor, ceiling):
    """Vertical dB range for the spectrum line: noise near the bottom,
    strongest signal near the top, rounded to 10 dB, at least 40 dB tall."""
    import math
    if not (math.isfinite(floor) and math.isfinite(ceiling)):
        return -120.0, 0.0
    low = math.floor((floor - 6) / 10) * 10
    high = math.ceil(max(ceiling + 6, low + 40) / 10) * 10
    return float(max(-160, low)), float(min(20, high))


def level_ticks(low, high, pixels):
    """Horizontal grid levels from the top of the range down."""
    step = 10 if (high - low) <= 60 and pixels >= 120 else 20
    if pixels < 60:
        step = max(step, (high - low) / 2)
    values = []
    value = high
    while value >= low - 1e-9:
        values.append(value)
        value -= step
    return values


def trace_points(db, left, right, top, bottom, low=-120.0, high=0.0):
    # Keep narrow peaks when FFT resolution exceeds the screen width.
    width = max(2, int(right-left))
    if len(db) > width:
        edges = np.linspace(0,len(db),width+1,dtype=int)
        values = np.maximum.reduceat(db,edges[:-1])
    else: values = db
    xs = np.linspace(left,right,len(values))
    ys = top+np.clip((high-values)/max(1e-9, high-low),0,1)*(bottom-top)
    return np.column_stack((xs,ys)).ravel().tolist()


class WaterfallCache:
    """Colour each waterfall row once and reuse it in later frames.

    A frame used to re-colour all HISTORY_ROWS rows. Rows only shift down by
    one when a new FFT row arrives, so only the new rows are coloured here.
    Levels are rounded to 1 dB: automatic levels drift slowly and would
    otherwise invalidate the cache on every frame.
    """
    def __init__(self):
        self.key = None
        self.lines = None
        self.pushed = 0

    @staticmethod
    def _colour(rows, width, floor, ceiling, palette, native):
        rows = np.asarray(rows, dtype=np.float32)
        if native and rows.shape[1] > width:
            edges = np.linspace(0, rows.shape[1], width + 1, dtype=int)
            values = np.maximum.reduceat(rows, edges[:-1], axis=1)
        else:
            x0, x1, w0, w1 = _pixel_weights(rows.shape[1], width)
            values = rows[:, x0] * w0 + rows[:, x1] * w1
        values = (values - floor) * (255 / max(1, ceiling - floor))
        np.clip(values, 0, 255, out=values)
        return _palette(palette)[values.astype(np.uint8)]

    def render(self, rows, width, height, floor, ceiling, pushed, *, palette=False, native=False):
        floor, ceiling = float(round(floor)), float(round(ceiling))
        start = rows.__array_interface__['data'][0]
        key = (rows.shape, start, width, floor, ceiling, palette, native)
        new = pushed - self.pushed
        if key != self.key or self.lines is None or new < 0 or new >= len(rows):
            self.lines = self._colour(rows, width, floor, ceiling, palette, native)
        elif new:
            self.lines[new:] = self.lines[:-new]
            self.lines[:new] = self._colour(rows[:new], width, floor, ceiling, palette, native)
        self.key, self.pushed = key, pushed
        if native:
            return self.lines[:height]
        index = np.rint(np.linspace(0, len(rows) - 1, height)).astype(np.intp)
        return self.lines[index]
