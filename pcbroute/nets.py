# nets.py : one answer everywhere to "is this a power / ground net" (it goes to a plane, it is not routed
# as a signal, it gets plane vias).
#
# A net is power when it has no name (no-connect), matches one of the power patterns (GND, AGND, +rails,
# VCC*/VDD*/VSS*, or the config's `power_nets`), has a plane zone on an inner layer of the board, or sits on a
# pin the pin-name library (pcbroute/library/) calls power or ground and has a zone to land on.
import re

POWER = ['^GND$', r'^(/.*/)?[AD]?GND(_.*)?$', r'^\+', r'^(/.*/)?V(CC|DD|SS)']
_extra = []
_planes = set()


def configure(patterns=None, board=None):
    """patterns: extra regexes from the config (`power_nets`); board: learn the nets with inner plane zones"""
    global _extra
    if patterns:
        _extra = [p for p in patterns if p not in POWER]
    if board is not None:
        learn(board)


def learn(board):
    """nets with a plane zone on an inner layer, and nets on the power and ground pins of FPGAs (and other parts
    of a family in the pin-name library)"""
    layers = board.get('layers') or []
    outer = {layers[0], layers[-1]} if layers else set()
    for z in board.get('zones', []):
        if z.get('net') and any(L not in outer for L in z.get('layers', [])):
            _planes.add(z['net'])
    # a net on an FPGA power pin is power only where it has copper to land on (a zone on any layer): a local
    # supply with no zone (a filtered VCCADC through a ferrite and a decap) has to be routed as a track, with
    # its netclass, or nothing connects it (on a test board it was never routed)
    zoned = {z.get('net') for z in board.get('zones', []) if z.get('net')}
    from . import library
    _planes.update(n for n in library.power_pin_nets(board) if n in zoned)


def patterns():
    return POWER + _extra


def is_power(n):
    if not n or n.startswith('unconnected') or n.startswith('__'):
        return True
    if n in _planes:
        return True
    return any(re.search(p, n) for p in POWER + _extra)
