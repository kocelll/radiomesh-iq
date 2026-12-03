"""Reader-facing labels; original decoder records stay intact."""
def sender(record):
    return str(record.get('mc_name') or record.get('from') or 'Nieznany')

def confidence(record):
    value=record.get('confidence','')
    return {'verified':'Zweryfikowana','candidate':'Niepotwierdzona'}.get(value,value or 'Nieokreślona')

def signal_status(running,stopping,device,config,frames,verified,drops):
    state='Zatrzymywanie' if running and stopping else ('Odbiór' if running else 'Zatrzymany')
    frequency=config.get('frequency')
    frequency=f'{frequency/1e6:.6f} MHz' if isinstance(frequency,(int,float)) else 'RF —'
    profile=config.get('multi_mode') if config.get('multi_mode')!='Pojedynczy preset' else None
    profile=profile or f"{config.get('protocol','—')} · SF{config.get('sf','—')} / BW {config.get('bw',0)/1000:g} kHz"
    return f'{state} · {device} · {frequency} · {profile}\nRamki: {frames} · zweryfikowane: {verified} · pominięte fragmenty: {drops}'
