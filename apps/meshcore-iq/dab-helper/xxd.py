"""Minimal `xxd -i -n NAME INPUT OUTPUT` for the welle-cli build on Windows."""
import sys

args = sys.argv[1:]
name = args[args.index('-n') + 1]
inp, out = [a for i, a in enumerate(args) if a not in ('-i', '-n') and (i == 0 or args[i - 1] != '-n')][-2:]
data = open(inp, 'rb').read()
lines = [f'unsigned char {name}[] = {{']
for i in range(0, len(data), 12):
    lines.append('  ' + ', '.join(f'0x{b:02x}' for b in data[i:i + 12]) + ',')
lines.append('};')
lines.append(f'unsigned int {name}_len = {len(data)};')
open(out, 'w', encoding='ascii').write('\n'.join(lines) + '\n')
