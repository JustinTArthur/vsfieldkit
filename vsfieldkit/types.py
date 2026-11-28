from decimal import Decimal
from enum import Enum
from fractions import Fraction
from typing import Callable, Sequence, Union

from vapoursynth import VideoFormat, VideoNode

try:
    from vapoursynth import PresetVideoFormat
except ImportError:
    from vapoursynth import PresetFormat as PresetVideoFormat

Factor = Union[int, float, Decimal, Fraction]

FormatSpecifier = Union[PresetVideoFormat, VideoFormat, VideoNode, int]

Resizer = Callable[..., VideoNode]
"""A function following the same signature as VapourSynth's built in
resize/resample kernels."""


class ChromaSubsampleScanning(Enum):
    SCAN_BLENDED = 'SCAN_BLENDED'
    """Internally, original field chroma is upsampled to have single line
    color. The final image is then resampled to the original subsampling
    format, causing each line's color to be blended with its neighbours.
    Currently the blending is performed *after* post-processing to allow
    post-processors access to the upsampled chroma data.
    """

    SCAN_LATEST = 'SCAN_LATEST'
    """The field that is new in a frame supplies the color for all lines of
    that frame."""

    SCAN_UPSAMPLED = 'SCAN_UPSAMPLED'
    """Returns a clip upsampled to have single line color. For example, if
    YUV420P8 clip was scanned, the resulting clip would be in YUV422P8
    ensure the original colors from each line's source are maintained."""


class InterlacingFilter(Enum):
    """Built-in filters to apply to progressive frames before their lines
    are split into interlaced fields."""

    CAMERA = 'CAMERA'
    """A two-line moving average, as commonly used by cameras to produce an
    interlaced output from progressive capture. Purely vertical, with a gentle
    roll-off that blurs some wanted detail and lets some aliasing through.
    Being an even-length filter, it shifts the picture up by half a
    progressive line."""

    HHI = 'HHI'
    """An 11-tap vertical low-pass filter from the Heinrich Hertz Institute,
    in common use since at least 1995, as given in the RACE/HAMLET deliverable
    *Specification of a Generic Format Converter* (S. Pigeon et al., 1995).
    Purely vertical and zero phase, with a flatter pass-band than CAMERA but
    a gentle roll-off that lets some aliasing through."""

    WESTON = 'WESTON'
    """A 9-line by 3-frame vertical-temporal filter derived from Martin
    Weston's BBC interlaced-to-progressive interpolator (US patent 4,789,893,
    figure 5). Used as a pre-filter, per Weston and Ackroyd's matched pre- and
    post-filter approach (IBC 1988), it removes line-rate twitter on
    stationary detail while keeping more vertical detail at low temporal
    frequencies than purely vertical filters. Zero phase."""

    WHP315 = 'WHP315'
    """The 19-line by 5-frame vertical-temporal filter of BBC R&D White Paper
    WHP 315, *Optimal Interlacing using Human Sensitivity Measurements*
    (K. C. Noland, 2016), whose pass-band is shaped by measured human
    sensitivity to interlacing aliases. Zero phase. The paper doesn't publish
    its coefficients; vsfieldkit's were designed from the paper's
    specification using its described method. Like the paper's, the design
    favors low average error over strictly meeting every band: it meets the
    specification's attenuation on average, but not at its worst points near
    band edges."""


VerticalTemporalKernel = Sequence[Sequence[float]]
"""A custom filter to apply before interlacing, as one sequence of vertical
taps (weights for the lines above, at and below the line being filtered) per
frame. The middle sequence applies to the frame supplying the field,
the ones before and after it to the frames before and after it. The middle
tap of each sequence applies to the line being filtered.

There must be an odd number of frames and of taps per frame, at most 25 of
each. Taps are not normalized, so they should sum to 1 to preserve
brightness.

For example, ``[[0.25, 0.5, 0.25]]`` is a 3-line vertical blur, and this
blends in a little of the neighboring frames::

    [
        [0.05, 0.10, 0.05],
        [0.15, 0.30, 0.15],
        [0.05, 0.10, 0.05],
    ]
"""


class InterlacedScanPostProcessor(Enum):
    BLEND_VERTICALLY = 'BLEND_VERTICALLY'
    """Blends the entire contents vertically to remove comb lines. You
    effectively lose close to half of the vertical detail as a side effect."""


class PulldownPattern(Enum):
    """Commonly found pulldown pattern."""

    ADVANCED_PULLDOWN = '2:3:3:2'
    """For 24000/1001p to 60000/1001i where no field-matching is needed
    in IVTC because the only "dirty" frames can be decimated."""

    EURO_PULLDOWN = '2:2:2:2:2:2:2:2:2:2:2:3'
    """For 24p to 50i with no speed-up or speed-down required."""

    MATCHED_PULLDOWN = '2'
    """Each progressive frame is laid out on an interlaced frame."""

    NTSC_FILM_PULLDOWN = '2:3:2:3'
    """For 24000/1001p to 60000/1001i with the least amount of judder.
    """
