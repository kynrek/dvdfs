"""C versions (fast.c) of the hot parts; without libdvdfast.so everything falls back to Python"""
import ctypes, os, threading
import stamps
SO = os.path.dirname(os.path.abspath(__file__)) + '/libdvdfast.so'
try:
    C = ctypes.CDLL(SO); C.nav.restype = C.navback.restype = ctypes.c_int64
    C.nav.argtypes = [ctypes.c_char_p, ctypes.c_int64, ctypes.c_int64]; C.navback.argtypes = [ctypes.c_char_p, ctypes.c_int64]
    C.patch.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_int64, ctypes.c_int64]
    C.fill.argtypes = [ctypes.c_char_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
except OSError: C = None
W = 4 << 20; own = threading.local()
def patch(buf, start, add):
    """the clocks of every sector of a bytearray from start on"""
    b = (ctypes.c_char * len(buf)).from_buffer(buf); C.patch(ctypes.addressof(b), len(buf), start, add); del b
def fill(buf):
    if C:
        n = len(buf); w = getattr(own, 'w', None)
        if w is None: w = own.w = ctypes.create_string_buffer(W)
        e = getattr(own, 'e', None)
        if e is None or len(e) < n: e = own.e = ctypes.create_string_buffer(max(n, 2 << 20))
        out = bytearray(n // stamps.SEC * stamps.OUT); o = (ctypes.c_char * len(out)).from_buffer(out)
        r = C.fill(buf, n, ctypes.addressof(o), e, w, W); del o
        if r == 0: return bytes(out)
    return stamps.fill(buf)
