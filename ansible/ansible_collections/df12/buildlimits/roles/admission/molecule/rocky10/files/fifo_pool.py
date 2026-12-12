"""Stand in for guildmaster: hold a FIFO open with tokens in it.

A FIFO keeps written bytes only while some process has it open, so this
service holds it open read-write for as long as it runs, after writing the
pool's tokens. The supervisor then reads and returns tokens exactly as it
would on /dev/guild.
"""

import os
import signal
import sys

path, tokens = sys.argv[1], int(sys.argv[2])
holder = os.open(path, os.O_RDWR)
os.write(holder, b"+" * tokens)
signal.pause()
