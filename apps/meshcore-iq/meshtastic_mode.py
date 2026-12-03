"""Meshtastic modem presets; RF frequency is independent of modem preset."""
PRESETS=[dict(title=name,bandwidth=str(bw),spreading_factor=str(sf),coding_rate=str(cr))
         for name,bw,sf,cr in [('Short Turbo',500,7,5),('Short Fast',250,7,5),
         ('Short Slow',250,8,5),('Medium Fast',250,9,5),('Medium Slow',250,10,5),
         ('Long Turbo',500,11,8),('Long Fast',250,11,5),('Long Moderate',125,11,8),
         ('Long Slow (deprecated)',125,12,8)]]
PRESETS.insert(0,dict(title='Warszawa — wiki.868.band / MediumFast EU868',frequency='869.525',bandwidth='250',spreading_factor='9',coding_rate='5'))

def rtl_rate(bw):return 250000 if bw<=125000 else (500000 if bw==250000 else 1000000)

def adapt(record):
    if record.get('proto')!='meshtastic':return record
    record['mc_type']=record.get('port_name') or 'MESHTASTIC_ENCRYPTED'
    record['mc_channel']=record.get('key') or ('domyślny PSK' if record.get('decrypted') else 'hash '+record.get('chan','?'))
    # AES-CTR + plausible protobuf is not authentication or a valid MAC.
    if (record.get('decrypted') or record.get('payload_decoded')) and not record.get('pki'):
        record['confidence']='odczyt PSK — bez MAC'
        if record.get('key')=='plain':
            record['mc_channel']='PLwaw / bez szyfrowania (nazwa z konfiguracji, możliwa kolizja hash)'
            record['confidence']='jawny protobuf — bez uwierzytelnienia'
    return record
