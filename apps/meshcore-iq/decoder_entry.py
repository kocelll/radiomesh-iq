"""Entry point for the isolated C++ LoRa decoder."""
import sys

from native_protocols import process_file


if __name__ == '__main__':
    process_file(sys.argv[1])
