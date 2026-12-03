"""Local error reports only: no channel keys, raw samples or message bodies."""
from pathlib import Path
import json,time,traceback,sys
FIELDS=('protocol','multi_mode','frequency','rate','bw','sf','offset','rtl_index','gain','ppm','input_kind')
def error_directory():
    if getattr(sys,'frozen',False):
        from platform_paths import user_data
        return user_data()/'diagnostics'
    return Path(__file__).resolve().parents[2]/'articles/2026-10-04-malahit-meshcore/diagnostics'
def write_error(where,error,cfg=None):
    folder=error_directory();folder.mkdir(parents=True,exist_ok=True)
    path=folder/f'error-{time.strftime("%Y%m%d-%H%M%S")}-{time.time_ns()}.json'
    # Exception frames only: values and message data are not serialized.
    frames=traceback.extract_tb(error.__traceback__) if error.__traceback__ else []
    report=dict(local_time=time.strftime('%Y-%m-%d %H:%M:%S %z'),component=where,error_type=type(error).__name__,error=str(error),settings={k:(cfg or {})[k] for k in FIELDS if k in (cfg or {})},stack=[dict(file=f.filename,line=f.lineno,function=f.name) for f in frames],rtl_log=getattr(error,'rtl_log',[]))
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');return path
