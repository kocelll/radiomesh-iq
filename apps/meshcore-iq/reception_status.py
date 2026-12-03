"""Stages from observed counters; energy detection never implies valid packets."""
import time
import json
from collections import deque
from math import ceil
from statistics import median


def trial_summary(trials):
    lines = ['Porównanie prób · wyniki dostarczone w czasie pomiaru']
    for index, trial in enumerate(trials, 1):
        duration = trial['duration']
        config = trial['config']
        lines.append(f"Próba {index} · {trial['utc']} · {duration:.1f} s · {trial['device']}")
        labels = {'frequency':'RF [Hz]', 'rate':'I/Q [Hz]', 'gain':'Gain [dB]',
                  'sf':'SF', 'bw':'BW [Hz]', 'threshold':'Próg [dB]', 'ppm':'PPM',
                  'offset':'Offset [Hz]', 'protocol':'Protokół', 'multi_mode':'Tryb',
                  'lora_engine':'Silnik'}
        lines.append(' · '.join(f'{label}: {config[key]}' for key,label in labels.items() if key in config))
        lines.append(f"Ramki: {trial['frames']*60/duration:.1f}/min · "
                     f"unikalne wiadomości: {len(trial['unique'])*60/duration:.1f}/min · "
                     f"praca dekodera: {trial['decode']:.2f} s")
        for field in ('rssi','snr'):
            values = trial[field]
            value = f'{median(values):.1f} ({len(values)} pomiarów)' if values else 'brak pomiarów'
            lines.append(f'{field.upper()} · mediana: {value}')
    if not trials:
        lines.append('Brak zakończonych prób.')
    return '\n'.join(lines)


class DecodeTiming:
    """Recent successful decoder calls, including fragments without records."""
    def __init__(self, limit=100):
        self.samples = deque(maxlen=limit)

    def clear(self):
        self.samples.clear()

    def add(self, queue_s, decode_s):
        self.samples.append((queue_s, decode_s))

    def summary(self):
        count = len(self.samples)
        if not count:
            return 'Czas dekodowania: oczekiwanie na pomiary.'
        lines = [f'Czas przetwarzania · ostatnie fragmenty: {count}']
        for name, values in zip(('Czekanie w kolejce', 'Praca dekodera'), zip(*self.samples)):
            row = f'{name}: ostatnio {values[-1]:.2f} s · mediana {median(values):.2f} s'
            if count >= 20:
                row += f' · P95 {sorted(values)[ceil(.95 * count) - 1]:.2f} s'
            lines.append(row)
        return '\n'.join(lines)


def native_crc_stats(log):
    """Count native PHY attempts only where the decoder reports them."""
    accepted = failures = reports = 0
    for line in log.splitlines():
        if not line.startswith('[NATIVE] {'):
            continue
        try:
            stats = json.loads(line[len('[NATIVE] '):])
            good, bad = stats['accepted'], stats['crc_failures']
        except (ValueError, KeyError, TypeError):
            continue
        if type(good) is int and type(bad) is int and min(good, bad) >= 0:
            accepted += good
            failures += bad
            reports += 1
    return reports, accepted, failures

def stages(samples,last_sample,bursts,frames,messages,running,pending=0):
    fresh=samples>0 and time.monotonic()-last_sample<2
    input_state='napływają' if running and fresh else ('brak nowych od 2 s' if running and samples else ('oczekiwanie' if running else 'zatrzymane'))
    detail=' · radio zatrzymane, trwa opróżnianie kolejki' if not running and pending else ''
    return f'Próbki: {input_state} ({samples:,}) · fragmenty do dekodera: {bursts} · rozpoznane ramki: {frames} · wiadomości: {messages} · kolejka: {pending}'+detail
