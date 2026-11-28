"""Design the WHP 315 vertical-temporal interlacing prefilter from the paper's
own figure 7 specification bands (embedded 256x256 raster, page 12).

Zero-phase, symmetric 19 lines x 5 frames. Weighted least squares
("frequency sampling ... minimises the average weighted error", section 5),
weights = 1 / tolerance taken from the BT.709 limits of figure 6.

The white paper can't be redistributed, so fetch it from BBC R&D:
    https://downloads.bbc.co.uk/rd/pubs/whp/whp-pdf-files/WHP315.pdf
then extract the figure 7 raster losslessly with poppler's pdfimages:
    pdfimages -png -f 12 -l 12 WHP315.pdf fig7
    python design_whp315_filter.py fig7-000.png

Requires numpy and Pillow. Prints the band performance and the tap tuples
used in vsfieldkit/interlacing.py.
"""
import sys

import numpy as np
from PIL import Image

NV, NT = 19, 5
KV, KT = NV // 2, NT // 2

bands = np.array(Image.open(sys.argv[1]).convert('L'))
n = bands.shape[0]
# Pixel centres; row 0 is V=0.5, column 0 is T=0 (verified by the exact
# complementarity of the figure 5 template under (T,V)->(.5-T,.5-V)).
t = (np.arange(n) + 0.5) / (2 * n)
v = ((n - 1 - np.arange(n)) + 0.5) / (2 * n)
tt, vv = np.meshgrid(t, v)

pass_ripple = 10 ** (0.05 / 20) - 1
spec = {  # grey: (desired, tolerance)
    255: (1.0, pass_ripple),
    190: (None, None),  # transition: don't care
    125: (0.0, 10 ** (-12 / 20)),
    60: (0.0, 10 ** (-40 / 20)),
    0: (0.0, 10 ** (-50 / 20)),
}
desired = np.zeros_like(tt)
weight = np.zeros_like(tt)
for grey, (d, tol) in spec.items():
    m = bands == grey
    if d is not None:
        desired[m] = d
        weight[m] = 1 / tol

# Basis: H(v,t) = sum_k sum_j a[k,j] cos(2 pi k v) cos(2 pi j t)
cols = [np.cos(2 * np.pi * k * vv) * np.cos(2 * np.pi * j * tt)
        for k in range(KV + 1) for j in range(KT + 1)]
A = np.stack([c.ravel() for c in cols], 1) * weight.ravel()[:, None]
b = desired.ravel() * weight.ravel()
# DC gain constraint: sum a = 1
C = np.ones((1, A.shape[1]))
kkt = np.block([[A.T @ A, C.T], [C, np.zeros((1, 1))]])
a = np.linalg.solve(kkt, np.concatenate([A.T @ b, [1.0]]))[:-1]
a = a.reshape(KV + 1, KT + 1)

# Convert cosine series to taps h[t][v]
h = np.zeros((NT, NV))
for k in range(KV + 1):
    for j in range(KT + 1):
        c = a[k, j] / ((1 if k == 0 else 2) * (1 if j == 0 else 2))
        for sk in ({0} if k == 0 else {k, -k}):
            for sj in ({0} if j == 0 else {j, -j}):
                h[KT + sj, KV + sk] += c


def resp(h, v, t):
    H = 0
    for ti in range(NT):
        for vi in range(NV):
            H = H + (h[ti, vi]
                     * np.cos(2 * np.pi * (vi - KV) * v)
                     * np.cos(2 * np.pi * (ti - KT) * t))
    return H


H = resp(h, vv, tt)
db = 20 * np.log10(np.maximum(np.abs(H), 1e-9))
print('sum', h.sum())
print('pass max dev dB', np.abs(db[bands == 255]).max(),
      'mean', np.abs(db[bands == 255]).mean())
for g, need in ((125, 12), (60, 40), (0, 50)):
    print(f'stop {need}dB: worst {-db[bands == g].max():.1f} dB, '
          f'mean {-db[bands == g].mean():.1f} dB')
for name, row in (('CURRENT', h[KT]), ('ADJACENT', h[KT + 1]),
                  ('OUTER', h[KT + 2])):
    print(f'_WHP315_{name}_FRAME_TAPS = (')
    values = [f'{x:.9f}' if x < 0 else f' {x:.9f}' for x in row]
    for i in range(0, NV, 4):
        print('    ' + ', '.join(values[i:i + 4]) + ',')
    print(')')
