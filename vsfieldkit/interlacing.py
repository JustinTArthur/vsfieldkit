from collections.abc import Sequence
from fractions import Fraction
from itertools import cycle, islice
from math import ceil, floor
from typing import Optional, Union

from vapoursynth import (
    Error,
    FieldBased,
    SampleType,
    VideoFrame,
    VideoNode,
    core,
)

from vsfieldkit.kernels import resample_chroma_with_spline36
from vsfieldkit.types import (
    InterlacingFilter,
    PulldownPattern,
    Resizer,
    VerticalTemporalKernel,
)
from vsfieldkit.util import assume_progressive, convert_format_if_needed

_MAX_KERNEL_SIZE = 25  # std.Convolution's 1D limit; also within Expr's 26

# Vertical-temporal interlacing prefilter of BBC R&D White Paper WHP 315
# (K. C. Noland, "Optimal Interlacing using Human Sensitivity Measurements",
# 2016): 19 lines by 5 frames, zero phase. The paper doesn't publish its
# coefficients, so these were designed per its section 5: a weighted
# least-squares fit to the figure 7 specification bands with weights from the
# BT.709-derived tolerances of figure 6 and unity DC gain. See
# tools/design_whp315_filter.py to reproduce them.
#
# The kernel is symmetric in time, so three vertical kernels cover the five
# frames: the frame supplying the field, the frames either side of it, and the
# frames two away.
_WHP315_CURRENT_FRAME_TAPS = (
    -0.001566028, -0.000097478, -0.002002275, -0.000986379,
    0.020518236,  0.002665535, -0.073744835, -0.003868761,
    0.306285858,  0.504351537,  0.306285858, -0.003868761,
    -0.073744835,  0.002665535,  0.020518236, -0.000986379,
    -0.002002275, -0.000097478, -0.001566028,
)
_WHP315_ADJACENT_FRAME_TAPS = (
    -0.000221227,  0.005661565,  0.001604910, -0.016662576,
    -0.002284116,  0.031181443,  0.001964450, -0.043529223,
    -0.000729436,  0.048450978, -0.000729436, -0.043529223,
    0.001964450,  0.031181443, -0.002284116, -0.016662576,
    0.001604910,  0.005661565, -0.000221227,
)
_WHP315_OUTER_FRAME_TAPS = (
    -0.003465234, -0.000670593,  0.007152570,  0.000746307,
    -0.009268807, -0.000456802,  0.008006816,  0.000243361,
    -0.003140884, -0.000095665, -0.003140884,  0.000243361,
    0.008006816, -0.000456802, -0.009268807,  0.000746307,
    0.007152570, -0.000670593, -0.003465234,
)

_BUILT_IN_KERNELS = {
    InterlacingFilter.CAMERA: ((0.0, 0.5, 0.5),),
    # HAMLET deliverable R2110/WP2/DS/S/006/b1, section 5.3, table 1
    InterlacingFilter.HHI: ((
        -0.004, 0.008, 0.025, -0.123, 0.230, 0.728,
        0.230, -0.123, 0.025, 0.008, -0.004,
    ),),
    # Weston's deinterlacer (US 4,789,893 fig. 5) interpolates a missing line
    # from the current field's lines at +/-1 and +/-3 and the adjacent fields'
    # lines at 0, +/-2 and +/-4, passing existing lines through. Together
    # that's a filter on interlaced (half-populated) input with gain 2; halved,
    # it's the equivalent progressive pre-filter, whose response at an alias
    # frequency and at its alias always sums to 1.
    InterlacingFilter.WESTON: (
        (0.0155, 0.0, -0.058, 0.0, 0.085, 0.0, -0.058, 0.0, 0.0155),
        (0.0, -0.013, 0.0, 0.263, 0.5, 0.263, 0.0, -0.013, 0.0),
        (0.0155, 0.0, -0.058, 0.0, 0.085, 0.0, -0.058, 0.0, 0.0155),
    ),
    InterlacingFilter.WHP315: (
        _WHP315_OUTER_FRAME_TAPS,
        _WHP315_ADJACENT_FRAME_TAPS,
        _WHP315_CURRENT_FRAME_TAPS,
        _WHP315_ADJACENT_FRAME_TAPS,
        _WHP315_OUTER_FRAME_TAPS,
    ),
}

Prefilter = Union[InterlacingFilter, VerticalTemporalKernel, None]


def interlace(
    clip: VideoNode,
    *,
    tff: bool,
    prefilter: Prefilter = None,
    subsampling_kernel: Resizer = resample_chroma_with_spline36,
    upsampling_kernel: Resizer = resample_chroma_with_spline36,
    dither_type: str = 'random'
) -> VideoNode:
    """Interlaces a progressive clip by taking alternate fields from
    successive frames, optionally after applying an anti-alias filter such
    as InterlacingFilter.WHP315. 2N progressive frames become N interlaced
    frames at half the frame rate.
    """
    kernel = _resolve_prefilter(prefilter)
    if len(clip) < 2:
        raise ValueError('At least 2 progressive frames are required.')
    _require_whole_field_chroma(clip)
    original_format = clip.format
    clip = assume_progressive(clip)
    native_chroma = _can_filter_native_chroma(clip, kernel)
    if native_chroma:
        field_rate_frames = clip
    else:
        field_rate_frames = convert_format_if_needed(
            clip,
            subsampling_h=0,
            kernel=upsampling_kernel,
            dither_type=dither_type
        )
    if kernel:
        field_rate_frames = _as_float(field_rate_frames)
    interlaced = _interlace_field_rate_frames(
        field_rate_frames,
        tff=tff,
        prefilter_kernel=kernel
    )
    return convert_format_if_needed(
        interlaced,
        format=original_format,
        kernel=core.resize.Point if native_chroma else subsampling_kernel,
        dither_type=dither_type
    )


def telecine(
    clip: VideoNode,
    *,
    tff: bool,
    pulldown_pattern: Union[str, PulldownPattern, None] = None,
    fpsnum: Optional[int] = None,
    fpsden: Optional[int] = 1,
    interlace_progressive_chroma: bool = True,
    pre_subsample_fields: bool = False,
    prefilter: Prefilter = None,
    subsampling_kernel: Resizer = resample_chroma_with_spline36,
    upsampling_kernel: Resizer = resample_chroma_with_spline36,
    dither_type: str = 'random'
) -> VideoNode:
    """Spreads the clip's frames across interlaced fields to produce an
    interlaced clip.
    """
    kernel = _resolve_prefilter(prefilter)
    if kernel and not interlace_progressive_chroma:
        raise ValueError(
            'prefilter alters every field, so it cannot be combined with '
            'interlace_progressive_chroma=False, which passes original '
            'frames through untouched.'
        )
    if kernel and pre_subsample_fields:
        raise ValueError(
            'prefilter would filter the crushed chroma of '
            'pre_subsample_fields, so the fields would no longer share the '
            'same chroma. Use one or the other.'
        )
    _require_whole_field_chroma(clip)
    clip = assume_progressive(clip)
    if kernel and _can_filter_native_chroma(clip, kernel):
        # Filtered and woven with chroma as is; the final conversion back to
        # the clip's format then only changes bit depth.
        upsampled = clip
    elif pre_subsample_fields and clip.format.subsampling_h > 0:
        y, cb, cr = clip.std.SplitPlanes()
        cb_halved = convert_format_if_needed(
            cb,
            kernel=subsampling_kernel,
            height=cb.height // 2
        )
        cr_halved = convert_format_if_needed(
            cr,
            kernel=subsampling_kernel,
            height=cr.height // 2
        )
        upsampled = core.std.ShufflePlanes(
            clips=(
                y,
                cb_halved.resize.Point(height=y.height),
                cr_halved.resize.Point(height=y.height)
            ),
            planes=(0, 0, 0),
            colorfamily=clip.format.color_family
        )
    else:
        upsampled = convert_format_if_needed(
            clip,
            subsampling_h=0,
            kernel=upsampling_kernel,
            dither_type=dither_type
        )
    if kernel:
        upsampled = _as_float(upsampled)

    if pulldown_pattern:
        interlaced = _telecine_by_pattern(
            clip,
            upsampled,
            pulldown_pattern=pulldown_pattern,
            tff=tff,
            pre_subsample_fields=pre_subsample_fields,
            interlace_progressive_chroma=interlace_progressive_chroma,
            prefilter_kernel=kernel,
            subsampling_kernel=subsampling_kernel,
            dither_type=dither_type,
        )
    elif fpsnum:
        interlaced = _telecine_by_time(
            clip,
            upsampled,
            fps=Fraction(fpsnum, fpsden),
            tff=tff,
            pre_subsample_fields=pre_subsample_fields,
            interlace_progressive_chroma=interlace_progressive_chroma,
            prefilter_kernel=kernel,
            subsampling_kernel=subsampling_kernel,
            dither_type=dither_type
        )
    else:
        raise ValueError('Either pulldown_pattern or fpsnum is required.')

    return interlaced


def weave_fields(
    clip: VideoNode
) -> VideoNode:
    """Creates an interlaced clip from an interleaved field frames clip, such
    as one created with core.std.SeparateFields()
    """
    return clip.std.DoubleWeave()[::2]


def _require_field_order(tff: Optional[bool]) -> None:
    # Reweave would fall back to clipa's _FieldBased, which the emulation
    # can't follow per frame, so callers always state the order.
    if tff is None:
        raise ValueError('tff is required to weave fields.')


def _native_reweave(
    first: VideoNode,
    second: VideoNode,
    tff: bool
) -> VideoNode:
    _require_field_order(tff)
    # Looked up on each call, as a function taken from core keeps the core it
    # was taken from.
    return core.std.Reweave(first, second, tff=tff)


def _emulated_reweave(
    first: VideoNode,
    second: VideoNode,
    tff: bool
) -> VideoNode:
    """Matches std.Reweave for VapourSynth versions without it, including
    tff taking precedence over the frames' _FieldBased, the output taking the
    frame rate of first, and second being extended by its last frame or
    trimmed to the length of first.
    """
    _require_field_order(tff)
    if (
        first.format is None
        or first.format != second.format
        or (first.width, first.height) != (second.width, second.height)
        or not first.width
    ):
        raise Error(
            'Reweave: both clips must have the same constant format and '
            'dimensions.'
        )
    if first.height % (1 << (first.format.subsampling_h + 1)):
        raise Error(
            'Reweave: clip height must be mod 2 in the smallest subsampled '
            'plane'
        )
    if len(second) < len(first):
        second = second + second[-1] * (len(first) - len(second))
    second = second[:len(first)]
    # SeparateFields honors _FieldBased over its tff argument, so the sources
    # are marked with the requested order for it to win as in Reweave.
    order = FieldBased.FIELD_TOP if tff else FieldBased.FIELD_BOTTOM
    first_fields = first.std.SetFieldBased(order).std.SeparateFields()[::2]
    second_fields = second.std.SetFieldBased(order).std.SeparateFields()[1::2]
    # The output takes the frame rate of first. Interleave makes any clips
    # it accepts with differing rates variable, so second takes the rate of
    # first instead, which only changes the durations of frames whose
    # properties aren't used. Only a variable rate first, which the output
    # keeps anyway, needs mismatch, as format and dimensions were checked.
    variable_rate = first.fps == 0
    if second_fields.fps != first_fields.fps and not variable_rate:
        second_fields = second_fields.std.AssumeFPS(first_fields)
    return weave_fields(
        core.std.Interleave(
            (first_fields, second_fields),
            mismatch=variable_rate
        )
    )


# std is part of the core library, so whether it has Reweave can't change
# between environments.
_reweave = (
    _native_reweave if hasattr(core.std, 'Reweave') else _emulated_reweave
)
"""Weaves the first field of each frame of the first clip with the second
field of the same frame of the second clip, as std.Reweave in VapourSynth
R83 and later. tff is required.
"""


def _as_float(clip: VideoNode) -> VideoNode:
    return convert_format_if_needed(
        clip,
        sample_type=SampleType.FLOAT,
        bits_per_sample=32,
        kernel=core.resize.Point
    )


def _can_filter_native_chroma(
    clip: VideoNode,
    kernel: Optional[VerticalTemporalKernel]
) -> bool:
    """Whether vertically subsampled chroma can be (pre)filtered and woven at
    its own resolution instead of being upsampled for interlacing and
    subsampled again per field, which loses the static detail interlaced
    chroma can carry across its two fields.

    zimg (and so VapourSynth's resize) sites each field's chroma rows of
    interlaced 4:2:0 where those rows sit in a progressive frame, for every
    _ChromaLocation, so weaving the rows of progressive frames is correctly
    sited as is. A kernel must be zero phase vertically, as it acts on each
    plane's own lines: an asymmetric kernel would shift chroma twice as far
    as luma.
    """
    return clip.format.subsampling_h == 1 and (
        kernel is None
        or all(tuple(taps) == tuple(reversed(taps)) for taps in kernel)
    )


def _require_whole_field_chroma(clip: VideoNode) -> None:
    if clip.format.subsampling_h > 1:
        raise ValueError(
            'Interlacing formats with vertical chroma subsampling greater '
            'than 2x is not supported.'
        )
    if (clip.height >> clip.format.subsampling_h) % 2:
        raise ValueError(
            'Each field needs whole lines in every plane, so the clip height '
            f'must be a multiple of {2 << clip.format.subsampling_h} for this '
            'format.'
        )


def _resolve_prefilter(
    prefilter: Prefilter
) -> Optional[VerticalTemporalKernel]:
    """Returns the validated kernel for a prefilter argument, or None."""
    if prefilter is None:
        return None
    if isinstance(prefilter, InterlacingFilter):
        return _BUILT_IN_KERNELS[prefilter]
    if isinstance(prefilter, (bool, str)):
        raise TypeError(
            'prefilter must be None, an InterlacingFilter such as '
            'InterlacingFilter.WHP315, or a sequence of per-frame vertical '
            'tap sequences.'
        )
    try:
        if any(isinstance(taps, (str, bytes)) for taps in prefilter):
            raise TypeError
        kernel = tuple(
            tuple(float(tap) for tap in frame_taps)
            for frame_taps in prefilter
        )
    except (TypeError, ValueError):
        raise TypeError(
            'A custom prefilter must be a sequence of per-frame sequences of '
            'numeric vertical taps, e.g. [[0.25, 0.5, 0.25]].'
        ) from None
    sizes = [len(kernel)] + [len(frame_taps) for frame_taps in kernel]
    if any(size % 2 == 0 or size > _MAX_KERNEL_SIZE for size in sizes):
        raise ValueError(
            f'A custom prefilter must have an odd number of frames, each with '
            f'an odd number of taps, at most {_MAX_KERNEL_SIZE} of each.'
        )
    if not any(any(frame_taps) for frame_taps in kernel):
        raise ValueError(
            'A custom prefilter needs at least one non-zero tap.'
        )
    return kernel


def _vertical_temporal_filter(
    clip: VideoNode,
    kernel: VerticalTemporalKernel
) -> VideoNode:
    """Applies a vertical-temporal kernel to a 32-bit float clip without
    vertical chroma subsampling. Clip start and end frames are repeated to
    fill the temporal window; std.Convolution mirrors lines at the picture's
    top and bottom.
    """
    fmt = clip.format
    vertical_radius = max(len(taps) for taps in kernel) // 2
    for plane in range(fmt.num_planes):
        width = clip.width >> (fmt.subsampling_w if plane else 0)
        height = clip.height >> (fmt.subsampling_h if plane else 0)
        # std.Convolution's own limits, checked now rather than per frame
        if width < 4 or height < 4 or height <= vertical_radius:
            raise ValueError(
                f'Every plane must be at least 4x4 and taller than '
                f'{vertical_radius} lines for this prefilter; plane {plane} '
                f'is {width}x{height}.'
            )

    radius = len(kernel) // 2
    length = len(clip)
    padded = clip[0] * radius + clip + clip[-1] * radius if radius else clip

    def offset_by(frames: int) -> VideoNode:
        return padded[radius + frames:radius + frames + length]

    def filter_vertically(frames: VideoNode, taps: Sequence[float]):
        if len(taps) == 1:
            taps = (0.0, taps[0], 0.0)  # Convolution needs at least 3
        # saturate=True keeps negative partial sums (False would abs() them)
        return frames.std.Convolution(
            matrix=taps,
            mode='v',
            divisor=1.0,
            saturate=True
        )

    # The current frame goes first so Expr copies its frame properties.
    filtered = [filter_vertically(clip, kernel[radius])]
    for distance in range(1, radius + 1):
        before, after = kernel[radius - distance], kernel[radius + distance]
        if before == after:
            # Frames that share a vertical kernel can be summed first
            if any(before):
                pair = core.std.Expr(
                    (offset_by(-distance), offset_by(distance)),
                    'x y +'
                )
                filtered.append(filter_vertically(pair, before))
            continue
        for frames, taps in ((-distance, before), (distance, after)):
            if any(taps):
                filtered.append(filter_vertically(offset_by(frames), taps))

    if len(filtered) == 1:
        return filtered[0]
    clip_vars = 'xyzabcdefghijklmnopqrstuvw'
    expr = ' '.join(
        [clip_vars[0], clip_vars[1]]
        + [f'+ {var}' for var in clip_vars[2:len(filtered)]]
        + ['+']
    )
    return core.std.Expr(filtered, expr)


def _interlace_field_rate_frames(
    clip: VideoNode,
    tff: bool,
    prefilter_kernel: Optional[VerticalTemporalKernel]
) -> VideoNode:
    """Weaves alternate fields of successive frames of a clip whose frames
    each represent one field time. Frame 2n supplies the first field of
    interlaced frame n and frame 2n+1 the second. A trailing odd frame is
    dropped after filtering, so it still informs its neighbor.
    """
    if prefilter_kernel:
        clip = _vertical_temporal_filter(clip, prefilter_kernel)
    clip = clip[:len(clip) - len(clip) % 2]
    return _reweave(clip[::2], clip[1::2], tff=tff)


def _pulldown_pattern_to_field_offsets(
    pattern: Sequence[int]
) -> Sequence[int]:
    offsets_pattern: list[int] = []
    lapsed_duration = 0
    field_idx = 0
    for frame_duration in pattern:
        field_offsets = cycle((field_idx, field_idx + 1))
        pulled_down_field_offsets = islice(
            field_offsets,
            lapsed_duration,
            lapsed_duration + frame_duration
        )
        offsets_pattern.extend(pulled_down_field_offsets)
        lapsed_duration += frame_duration
        field_idx += 2
    return offsets_pattern


def _telecine_by_pattern(
    clip: VideoNode,
    upsampled_clip: VideoNode,
    pulldown_pattern: Union[str, PulldownPattern],
    pre_subsample_fields: bool,
    subsampling_kernel: Resizer,
    dither_type: str,
    interlace_progressive_chroma: bool,
    prefilter_kernel: Optional[VerticalTemporalKernel],
    tff: bool
) -> VideoNode:
    if isinstance(pulldown_pattern, PulldownPattern):
        pulldown_pattern = pulldown_pattern.value
    pattern_parts = [
        int(field_duration)
        for field_duration
        in pulldown_pattern.split(':')
    ]
    pattern_duration = sum(pattern_parts)
    if pattern_duration % 2 != 0 or len(pattern_parts) == 1:
        # Abbreviated pattern.
        # Run twice, so we don't end on half a frame. A single-part pattern
        # is also run twice, as SelectEvery needs a cycle of at least 2.
        pattern_parts *= 2
    orig_cycle_size = len(pattern_parts)
    offsets_pattern = _pulldown_pattern_to_field_offsets(pattern_parts)

    if prefilter_kernel:
        # One progressive frame per field time, so the vertical-temporal
        # filter sees the pulled-down motion as it will be displayed.
        field_rate_frames = upsampled_clip.std.SelectEvery(
            cycle=orig_cycle_size,
            offsets=[field_offset // 2 for field_offset in offsets_pattern]
        )
        interlaced = _interlace_field_rate_frames(
            field_rate_frames,
            tff=tff,
            prefilter_kernel=prefilter_kernel
        )
    else:
        as_fields = upsampled_clip.std.SeparateFields(tff=tff)
        pulled_down_fields = as_fields.std.SelectEvery(
            cycle=orig_cycle_size * 2,
            offsets=offsets_pattern
        )
        # A clip can end partway through the pattern on an unpaired field.
        pulled_down_fields = pulled_down_fields[
            :len(pulled_down_fields) - len(pulled_down_fields) % 2
        ]
        interlaced = weave_fields(pulled_down_fields)

    # Resample our upsampled fields if required:
    if pre_subsample_fields:
        interlaced = convert_format_if_needed(
            interlaced,
            format=clip.format,
            kernel=core.resize.Point,
            dither_type=dither_type
        )
    else:
        interlaced = convert_format_if_needed(
            interlaced,
            format=clip.format,
            kernel=subsampling_kernel,
            dither_type=dither_type
        )

    if not interlace_progressive_chroma:
        # Restore original progressive frames but with interlaced metadata
        # First create a map of clean frames in new cycle pointing to
        # original frames in source cycle
        clean_frame_sources = {}
        for field_idx in range(0, len(offsets_pattern), 2):
            field_offset_1, field_offset_2 = (
                offsets_pattern[field_idx:field_idx + 2]
            )
            if (
                (field_offset_2 == field_offset_1 + 1)
                and field_offset_1 % 2 == 0
            ):
                clean_frame_sources[field_idx // 2] = (
                        field_offset_1 // 2
                )
        frame_cycle_size = len(offsets_pattern) // 2

        def restore_original_frames(n: int, f: VideoFrame):
            cycle_idx = floor(n // frame_cycle_size)
            frame_idx_in_cycle = n % frame_cycle_size
            if frame_idx_in_cycle in clean_frame_sources:
                orig_frame_offset = clean_frame_sources[frame_idx_in_cycle]
                orig_frame_num = (
                    (cycle_idx * orig_cycle_size)
                    + orig_frame_offset
                )
                orig_frame = clip.get_frame(orig_frame_num)
                fake_interlaced_frame = orig_frame.copy()
                fake_interlaced_frame.props = dict(f.props)
                return fake_interlaced_frame
            return f

        interlaced = interlaced.std.ModifyFrame(
            clips=(interlaced,),
            selector=restore_original_frames
        )
    return interlaced


def _telecine_by_time(
    clip: VideoNode,
    upsampled_clip: VideoNode,
    fps: Fraction,
    tff: bool,
    interlace_progressive_chroma: bool,
    pre_subsample_fields: bool,
    prefilter_kernel: Optional[VerticalTemporalKernel],
    subsampling_kernel: Resizer,
    dither_type: str,
) -> VideoNode:
    original_length = len(clip)
    original_fps = clip.fps
    original_duration = Fraction(original_length, clip.fps)
    new_length = ceil(fps * original_duration)
    new_field_rate = fps * 2

    def original_frame_num(time: Fraction) -> int:
        # Rounding new_length up can put the last field past the clip's end.
        return min(floor(time * original_fps), original_length - 1)

    if prefilter_kernel:
        # One progressive frame per field time, so the vertical-temporal
        # filter sees the pulled-down motion as it will be displayed.
        field_rate_clip = upsampled_clip.std.BlankClip(
            length=new_length * 2,
            fpsnum=new_field_rate.numerator,
            fpsden=new_field_rate.denominator
        )
        field_rate_frames = field_rate_clip.std.FrameEval(
            lambda n: upsampled_clip[
                original_frame_num(Fraction(n, new_field_rate))
            ]
        )
        interlaced = _interlace_field_rate_frames(
            field_rate_frames,
            tff=tff,
            prefilter_kernel=prefilter_kernel
        )
        # Frames came from the original clip, carrying its frame durations.
        interlaced = interlaced.std.SetFrameProps(
            _DurationNum=fps.denominator,
            _DurationDen=fps.numerator
        )
    else:
        original_fields = upsampled_clip.std.SeparateFields(tff=tff)
        new_clip = upsampled_clip.std.BlankClip(
            length=new_length,
            fpsnum=fps.numerator,
            fpsden=fps.denominator
        )
        new_fields = new_clip.std.SeparateFields(tff=tff)

        def select_original_frame_field(n: int, f: VideoFrame):
            time_at_new_start = Fraction(n, new_field_rate)
            orig_frame_num = original_frame_num(time_at_new_start)
            orig_field_num = (orig_frame_num * 2) + (n % 2)
            orig_field_frame = original_fields.get_frame(orig_field_num)

            new_field_frame = orig_field_frame.copy()
            new_field_frame.props['_DurationNum'] = f.props['_DurationNum']
            new_field_frame.props['_DurationDen'] = f.props['_DurationDen']
            return new_field_frame

        new_fields = new_fields.std.ModifyFrame(
            selector=select_original_frame_field,
            clips=(new_fields,)
        )

        interlaced = weave_fields(new_fields)

    # Resample our upsampled fields if required:
    if pre_subsample_fields:
        interlaced = convert_format_if_needed(
            interlaced,
            format=clip.format,
            kernel=core.resize.Point,
            dither_type=dither_type
        )
    else:
        interlaced = convert_format_if_needed(
            interlaced,
            format=clip.format,
            kernel=subsampling_kernel,
            dither_type=dither_type
        )

    if not interlace_progressive_chroma:
        def restore_original_frames(n: int, f: VideoFrame):
            time_at_1st_field = Fraction(n, fps)
            time_at_2nd_field = time_at_1st_field + Fraction(1, new_field_rate)
            orig_1st_field_frame_n = original_frame_num(time_at_1st_field)
            orig_2nd_field_frame_n = original_frame_num(time_at_2nd_field)
            if orig_1st_field_frame_n == orig_2nd_field_frame_n:
                orig_frame: VideoFrame = clip.get_frame(orig_1st_field_frame_n)
                fake_interlaced_frame = orig_frame.copy()
                fake_interlaced_frame.props = dict(f.props)
                return fake_interlaced_frame
            return f

        interlaced = interlaced.std.ModifyFrame(
            clips=(interlaced,),
            selector=restore_original_frames
        )

    return interlaced
