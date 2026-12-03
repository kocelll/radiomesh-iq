"""Offline comparison and decoding of an explicitly recorded RTL trial."""
from pathlib import Path
import json,numpy as np
def replay(folder,out,decode=True):
    import app
    from rtl_input import Channel
    from multi_eu868 import WideChannel,MODES
    folder=Path(folder);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    meta=json.loads((folder/'metadata.json').read_text(encoding='utf-8'));cfg=meta['settings']
    channel=WideChannel() if cfg.get('multi_mode',MODES[0])!=MODES[0] else Channel(cfg['bw'])
    recorded=np.fromfile(folder/'rtl-filtered.cf32',dtype='<c8');parts=[]
    if (folder/'rtl-raw.u8').exists():
        with (folder/'rtl-raw.u8').open('rb') as f:
            while raw:=f.read(20000):parts.append(channel.feed(raw))
    restored=np.concatenate(parts) if parts else np.empty(0,dtype=complex)
    n=min(len(recorded),len(restored));error=float(np.max(abs(recorded[:n]-restored[:n]))) if n else None
    result=dict(recorded_samples=len(recorded),restored_samples=len(restored),max_abs_difference=error,
                equal_sample_counts=len(recorded)==len(restored),decode_records=0,fragments=0)
    if decode:
        cfg=dict(cfg,input_kind='iq',swap=cfg.get('swap',False),offset=cfg.get('offset',0));rate=meta['filtered_rate'];gate=app.Gate(rate,cfg.get('threshold',10))
        def consume(burst):
            result['fragments']+=1;dest=out/f"capture-{result['fragments']:04d}";dest.mkdir()
            records,log=app.decode(burst,rate,cfg,dest);result['decode_records']+=len(records)
        for pos in range(0,len(recorded),rate//100):
            chunk=recorded[pos:pos+rate//100]
            if len(chunk)!=rate//100:break
            burst,_=gate.feed(chunk)
            if burst is not None:consume(burst)
        burst=gate.finish()
        if burst is not None:consume(burst)
    (out/'replay-report.json').write_text(json.dumps(result,indent=2),encoding='utf-8');return result
