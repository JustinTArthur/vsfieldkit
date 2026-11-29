"""Resampling the chroma of DV for 625-line systems (PAL DV).

Per IEC 61834-2 Figure 25, PAL DV 4:2:0 samples chroma line-sequentially
within each field: for each chroma row j of a field, Cr is taken from luma
field line 2j and Cb from luma field line 2j + 1, at the luma sample
positions of every other column. The planes are therefore staggered by one
luma field line, which no single ``_ChromaLocation`` can describe.

Each chroma plane is split into its fields and resampled as a progressive
picture with field-local geometry, then woven back. The DV source layout is
the same in both fields relative to their own luma lines, but the
destination's interlaced chroma siting differs between the fields, so each
field gets its own vertical shift. Temporal field order doesn't matter, only
whether a field is the top (even rows) or bottom (odd rows) one.
"""
from typing import Optional, Tuple, Union

from vapoursynth import (ChromaLocation, ColorFamily, Error, FieldBased,
                         SampleType, VideoNode, core)

from vsfieldkit.types import FormatSpecifier, Resizer
from vsfieldkit.util import CoreResizer, format_from_specifier

CHROMA_LOCATION_NAMES = {
    'left': ChromaLocation.CHROMA_LEFT,
    'center': ChromaLocation.CHROMA_CENTER,
    'top_left': ChromaLocation.CHROMA_TOP_LEFT,
    'top': ChromaLocation.CHROMA_TOP,
    'bottom_left': ChromaLocation.CHROMA_BOTTOM_LEFT,
    'bottom': ChromaLocation.CHROMA_BOTTOM,
}

# Source is 4:2:0: one source chroma sample spans 2 luma samples on each
# axis (of the field, vertically, when field-sampled).
SOURCE_CHROMA_PITCH = 2
# Vertical source chroma origins in field luma lines (Figure 25).
CR_FIELD_ORIGIN = 0.0
CB_FIELD_ORIGIN = 1.0


def _chroma_origins(
    chroma_location: ChromaLocation,
    subsampling_w: int,
    subsampling_h: int
) -> Tuple[float, float]:
    """Destination chroma sample origin (horizontal, vertical) in luma
    pixels for a siting and subsampling."""
    group_w, group_h = 1 << subsampling_w, 1 << subsampling_h
    if chroma_location in (
        ChromaLocation.CHROMA_LEFT,
        ChromaLocation.CHROMA_TOP_LEFT,
        ChromaLocation.CHROMA_BOTTOM_LEFT
    ):
        origin_h = 0.0
    else:
        origin_h = (group_w - 1) / 2
    if chroma_location in (
        ChromaLocation.CHROMA_TOP,
        ChromaLocation.CHROMA_TOP_LEFT
    ):
        origin_v = 0.0
    elif chroma_location in (
        ChromaLocation.CHROMA_BOTTOM,
        ChromaLocation.CHROMA_BOTTOM_LEFT
    ):
        origin_v = float(group_h - 1)
    else:
        origin_v = (group_h - 1) / 2
    return origin_h, origin_v


def _field_destination_origin(
    frame_origin: float,
    pitch: int,
    parity: int
) -> float:
    """Vertical origin of an interlaced destination's chroma within one
    field, in that field's luma lines.

    Per the convention zimg follows (ITU-T H.273 / ISO/IEC 23091-2 chroma
    sample location for fields), an interlaced plane's chroma rows sit
    at the progressive siting's frame positions, alternating between the
    fields: frame chroma row k = 2j + parity is at frame line
    pitch * k + frame_origin. For vertically subsampled chroma, that puts
    the two fields' samples at different positions relative to their own
    luma lines (e.g. 1/4 and 3/4 of the way between luma field lines for
    left/center siting).
    """
    return ((pitch - 1) * parity + frame_origin) / 2


def _plane_shift(
    destination_origin: float,
    source_origin: float,
    source_pitch: int,
    destination_pitch: int
) -> float:
    """A src_left/src_top value (in source chroma pixels) moving a plane
    sited at source_origin onto destination_origin (in luma pixels), from
    source pitch to destination pitch (luma pixels per chroma sample)."""
    return (
        (destination_origin - source_origin)
        + 0.5 * (source_pitch - destination_pitch)
    ) / source_pitch


def resample_pal_dv_chroma(
    clip: VideoNode,
    format: Optional[FormatSpecifier] = None,
    chroma_location: Union[str, int, ChromaLocation] = 'left',
    *,
    kernel: Resizer = CoreResizer('Spline36'),
    dither_type: Optional[str] = 'random',
    **resize_kwargs
) -> VideoNode:
    """Resamples the field-sequential 4:2:0 chroma of DV for 625-line
    systems (PAL DV) to a Y′CbCr format with conventional chroma siting.
    Luma is passed through untouched apart from any bit depth change.
    """
    target_format = format_from_specifier(format) if format else clip.format
    source_format = clip.format
    if (
        source_format is None
        or source_format.color_family != ColorFamily.YUV
        or source_format.subsampling_w != 1
        or source_format.subsampling_h != 1
    ):
        raise Error('Expected a Y′CbCr 4:2:0 clip.')
    if target_format.color_family != ColorFamily.YUV:
        raise Error(
            'Target format must be Y′CbCr. Convert the result to other color '
            'families afterwards.'
        )
    if target_format.subsampling_h > 1:
        raise Error(
            'Target formats with more than 2x vertical chroma subsampling '
            'are not supported for interlaced chroma.'
        )
    if clip.height % 4:
        raise Error('Frame height must be divisible by 4.')

    if isinstance(chroma_location, str):
        try:
            chroma_location = CHROMA_LOCATION_NAMES[chroma_location.lower()]
        except KeyError:
            raise Error(f'Unknown chroma location {chroma_location!r}.')
    else:
        try:
            chroma_location = ChromaLocation(chroma_location)
        except ValueError:
            raise Error(f'Unknown chroma location {chroma_location!r}.')

    destination_pitch_h = 1 << target_format.subsampling_w
    destination_pitch_v = 1 << target_format.subsampling_h
    destination_origin_h, destination_origin_v = _chroma_origins(
        chroma_location,
        target_format.subsampling_w,
        target_format.subsampling_h
    )
    src_left = _plane_shift(
        destination_origin_h,
        0.0,
        SOURCE_CHROMA_PITCH,
        destination_pitch_h
    )

    # Resample in floating point after converting the clip as a whole, so
    # chroma planes get chroma (not luma) range and offset handling.
    float_source = clip.resize.Point(
        format=source_format.replace(
            sample_type=SampleType.FLOAT,
            bits_per_sample=32
        ).id
    )
    chroma_width = clip.width >> target_format.subsampling_w
    chroma_height = clip.height >> target_format.subsampling_h

    def resample_plane(plane_idx: int, source_origin: float) -> VideoNode:
        plane = float_source.std.ShufflePlanes(
            planes=plane_idx,
            colorfamily=ColorFamily.GRAY
        )
        # Even rows are the top field and odd rows the bottom, regardless of
        # temporal order. SetFieldBased also deletes the _Field property that
        # SeparateFields adds, so resize treats each field as a progressive
        # picture rather than applying zimg's field parity offsets.
        fields = plane.std.SetFieldBased(
            FieldBased.FIELD_TOP
        ).std.SeparateFields().std.SetFieldBased(
            FieldBased.FIELD_PROGRESSIVE
        )
        resampled_fields = []
        for parity in (0, 1):
            src_top = _plane_shift(
                _field_destination_origin(
                    destination_origin_v,
                    destination_pitch_v,
                    parity
                ),
                source_origin,
                SOURCE_CHROMA_PITCH,
                destination_pitch_v
            )
            resampled_fields.append(kernel(
                fields[parity::2],
                width=chroma_width,
                height=chroma_height // 2,
                src_left=src_left,
                src_top=src_top,
                **resize_kwargs
            ))
        return core.std.Interleave(
            resampled_fields
        ).std.DoubleWeave(tff=True)[::2]

    cb = resample_plane(1, CB_FIELD_ORIGIN)
    cr = resample_plane(2, CR_FIELD_ORIGIN)
    resampled = core.std.ShufflePlanes(
        clips=(float_source, cb, cr),
        planes=(0, 0, 0),
        colorfamily=ColorFamily.YUV
    )

    dither_kwargs = {}
    if (
        dither_type is not None
        and target_format.sample_type == SampleType.INTEGER
        and (
            source_format.sample_type == SampleType.FLOAT
            or target_format.bits_per_sample < source_format.bits_per_sample
        )
    ):
        dither_kwargs['dither_type'] = dither_type
    resampled = resampled.resize.Point(
        format=target_format.id,
        **dither_kwargs
    )
    # Restore the source frames' properties (e.g. _FieldBased, _Field).
    resampled = core.std.CopyFrameProps(resampled, clip)
    if target_format.subsampling_w or target_format.subsampling_h:
        resampled = resampled.std.SetFrameProps(
            _ChromaLocation=chroma_location.value
        )
    else:
        resampled = resampled.std.RemoveFrameProps(props='_ChromaLocation')
    return resampled
